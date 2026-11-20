"""Reminder job core: window -> agenda -> claim -> validate -> send -> record.

Idempotency: a row (cita_id, tipo, canal) is inserted and committed as
'pending' BEFORE calling the provider. If the insert hits the unique
constraint, the reminder was already claimed and is skipped. If the process
dies between claim and send, the row stays 'pending' and is flagged for
manual review instead of being resent (a missed reminder beats a duplicate).

DRY_RUN performs no database writes: claiming in dry run would block the real
send later. It only logs what would be sent.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agenda.base import ESTADOS_RECORDABLES, AgendaRepository, Cita
from app.channels.comun import ResultadoEnvio
from app.channels.sms import texto_recordatorio, validar_config_sms
from app.config import Settings
from app.models import (
    Canal,
    CursorVentana,
    EstadoRecordatorio,
    RecordatorioEnviado,
    TipoRecordatorio,
)
from app.services.ventanas import Ventana, calcular_ventana, fecha_hora_local
from app.telefonos import enmascarar, hash_telefono, normalizar_movil_co

logger = logging.getLogger(__name__)

CODIGO_REVISION = "requiere_revision"


class CanalPlantilla(Protocol):
    def enviar_plantilla(self, to_e164: str, parametros: Sequence[str]) -> ResultadoEnvio: ...


class CanalSms(Protocol):
    def enviar_sms(self, to_e164: str, contenido: str) -> ResultadoEnvio: ...


class RecordatoriosConfigError(RuntimeError):
    pass


@dataclass
class Resumen:
    evaluadas: int = 0
    enviadas: int = 0
    omitidas: int = 0
    fallidas: int = 0
    pendientes_revision: int = 0
    sms_enviados: int = 0
    sms_fallidos: int = 0
    alertas: int = 0
    motivos_omision: dict[str, int] = field(default_factory=dict)

    def omitir(self, motivo: str) -> None:
        self.omitidas += 1
        self.motivos_omision[motivo] = self.motivos_omision.get(motivo, 0) + 1


def _aware(valor: datetime) -> datetime:
    # SQLite returns naive datetimes even for timezone=True columns; values are stored in UTC.
    return valor if valor.tzinfo is not None else valor.replace(tzinfo=UTC)


def primer_nombre(nombre_completo: str) -> str:
    partes = nombre_completo.split()
    return partes[0].title() if partes else ""


class ServicioRecordatorios:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        agenda: AgendaRepository,
        whatsapp: CanalPlantilla,
        sms: CanalSms | None = None,
        reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._s = settings
        self._sessions = session_factory
        self._agenda = agenda
        self._whatsapp = whatsapp
        self._sms = sms if settings.sms_enabled else None
        self._reloj = reloj
        self._intervalo = timedelta(minutes=settings.job_interval_minutes)
        self._tipos = [TipoRecordatorio(t) for t in settings.recordatorio_tipos.split(",")]
        if not settings.dry_run:
            faltantes = [
                nombre
                for nombre, valor in (
                    ("TELEFONO_HASH_KEY", settings.telefono_hash_key),
                    ("CLINICA_TELEFONO_CONTACTO", settings.clinica_telefono_contacto),
                )
                if not valor
            ]
            if faltantes:
                raise RecordatoriosConfigError(f"missing settings: {', '.join(faltantes)}")
        if settings.sms_enabled:
            validar_config_sms(settings)  # SMS on: Brevo settings must exist at startup
            if sms is None:
                raise RecordatoriosConfigError("SMS_ENABLED=true but no SMS client was provided")

    # ---- public API -------------------------------------------------------

    def ejecutar(self) -> Resumen:
        ahora = self._reloj()
        resumen = Resumen()
        with self._sessions() as session:
            if not self._s.dry_run:
                resumen.pendientes_revision = self._marcar_pendientes_viejos(session, ahora)
            for tipo in self._tipos:
                self._procesar_tipo(session, tipo, ahora, resumen)
        logger.info(
            "run summary dry_run=%s evaluadas=%d enviadas=%d omitidas=%d fallidas=%d "
            "pendientes_revision=%d sms_enviados=%d sms_fallidos=%d alertas=%d motivos=%s",
            self._s.dry_run,
            resumen.evaluadas,
            resumen.enviadas,
            resumen.omitidas,
            resumen.fallidas,
            resumen.pendientes_revision,
            resumen.sms_enviados,
            resumen.sms_fallidos,
            resumen.alertas,
            resumen.motivos_omision,
        )
        return resumen

    # ---- per type ---------------------------------------------------------

    def _procesar_tipo(
        self, session: Session, tipo: TipoRecordatorio, ahora: datetime, resumen: Resumen
    ) -> None:
        cursor = session.get(CursorVentana, tipo)
        ventana = calcular_ventana(
            tipo, ahora, self._intervalo, cursor_utc=_aware(cursor.hasta_utc) if cursor else None
        )
        if ventana is None:
            return
        # If the agenda query fails, the exception propagates and the cursor is not
        # advanced, so the next run covers this window again.
        citas = self._agenda.citas_entre(ventana.desde_utc, ventana.hasta_utc)
        for cita in citas:
            resumen.evaluadas += 1
            self._procesar_cita(session, cita, ventana, resumen)
        if not self._s.dry_run:
            self._guardar_cursor(session, ventana)

    def _guardar_cursor(self, session: Session, ventana: Ventana) -> None:
        cursor = session.get(CursorVentana, ventana.tipo)
        if cursor is None:
            session.add(CursorVentana(tipo=ventana.tipo, hasta_utc=ventana.hasta_utc))
        else:
            cursor.hasta_utc = ventana.hasta_utc
        session.commit()

    # ---- per appointment --------------------------------------------------

    def _motivo_exclusion(self, cita: Cita) -> str | None:
        if cita.estado not in ESTADOS_RECORDABLES:
            return f"estado_{cita.estado}"
        if not cita.opt_in_whatsapp:
            return "sin_opt_in_whatsapp"
        minimo = timedelta(hours=self._s.min_anticipacion_horas)
        if minimo and cita.creado_utc is not None and cita.inicio_utc - cita.creado_utc < minimo:
            return "poca_anticipacion"
        return None

    def _procesar_cita(
        self, session: Session, cita: Cita, ventana: Ventana, resumen: Resumen
    ) -> None:
        motivo = self._motivo_exclusion(cita)
        if motivo:
            resumen.omitir(motivo)
            return

        telefono = normalizar_movil_co(cita.telefono)

        if self._s.dry_run:
            if telefono is None:
                resumen.omitir("telefono_invalido")
                return
            logger.info(
                "DRY_RUN would send cita=%s tipo=%s canal=whatsapp to=%s",
                cita.id,
                ventana.tipo,
                enmascarar(telefono),
            )
            self._whatsapp.enviar_plantilla(telefono, self._parametros(cita))
            resumen.enviadas += 1
            return

        fila = self._reclamar(
            session, cita, ventana.tipo, telefono or cita.telefono, Canal.WHATSAPP
        )
        if fila is None:
            resumen.omitir("ya_reclamado")
            return

        if telefono is None:
            fila.estado = EstadoRecordatorio.SKIPPED
            fila.error_codigo = "telefono_invalido"
            session.commit()
            logger.warning(
                "skipped cita=%s tipo=%s reason=telefono_invalido", cita.id, ventana.tipo
            )
            resumen.omitir("telefono_invalido")
            return

        resultado = self._whatsapp.enviar_plantilla(telefono, self._parametros(cita))
        if resultado.ok:
            fila.estado = EstadoRecordatorio.SENT
            fila.provider_message_id = resultado.message_id
            resumen.enviadas += 1
            session.commit()
            return
        fila.estado = EstadoRecordatorio.FAILED
        fila.error_codigo = resultado.error_codigo
        fila.error_detalle = resultado.error_detalle
        resumen.fallidas += 1
        session.commit()
        self._tras_fallo_whatsapp(session, cita, ventana.tipo, telefono, resultado, resumen)

    # ---- fallback ---------------------------------------------------------

    def _tras_fallo_whatsapp(
        self,
        session: Session,
        cita: Cita,
        tipo: TipoRecordatorio,
        telefono: str,
        fallo_wa: ResultadoEnvio,
        resumen: Resumen,
    ) -> None:
        """Synchronous fallback only: the status webhook is not active yet."""
        if self._sms is None:
            self._alertar(resumen, cita, tipo, "whatsapp_failed_sms_disabled", fallo_wa)
            return
        if not cita.opt_in_sms:
            self._alertar(resumen, cita, tipo, "whatsapp_failed_sin_opt_in_sms", fallo_wa)
            return
        fila = self._reclamar(session, cita, tipo, telefono, Canal.SMS)
        if fila is None:
            return  # SMS already claimed for this cita/tipo
        fecha, hora = fecha_hora_local(cita.inicio_utc, self._s.timezone)
        contenido = texto_recordatorio(fecha, hora, cita.sede, self._s.clinica_telefono_contacto)
        resultado = self._sms.enviar_sms(telefono, contenido)
        if resultado.ok:
            fila.estado = EstadoRecordatorio.SENT
            fila.provider_message_id = resultado.message_id
            resumen.sms_enviados += 1
        else:
            fila.estado = EstadoRecordatorio.FAILED
            fila.error_codigo = resultado.error_codigo
            fila.error_detalle = resultado.error_detalle
            resumen.sms_fallidos += 1
        session.commit()
        if not resultado.ok:
            self._alertar(resumen, cita, tipo, "whatsapp_and_sms_failed", fallo_wa, resultado)

    def _alertar(
        self,
        resumen: Resumen,
        cita: Cita,
        tipo: TipoRecordatorio,
        motivo: str,
        fallo_wa: ResultadoEnvio,
        fallo_sms: ResultadoEnvio | None = None,
    ) -> None:
        resumen.alertas += 1
        logger.error(
            "ALERT reminder not delivered, manual follow-up required cita=%s tipo=%s motivo=%s "
            "wa_error=%s sms_error=%s",
            cita.id,
            tipo,
            motivo,
            fallo_wa.error_codigo,
            fallo_sms.error_codigo if fallo_sms else None,
        )

    def _reclamar(
        self, session: Session, cita: Cita, tipo: TipoRecordatorio, telefono: str, canal: Canal
    ) -> RecordatorioEnviado | None:
        clave = self._s.telefono_hash_key.get_secret_value().encode()
        fila = RecordatorioEnviado(
            cita_id=cita.id,
            tipo=tipo,
            canal=canal,
            estado=EstadoRecordatorio.PENDING,
            telefono_hash=hash_telefono(telefono, clave),
        )
        session.add(fila)
        try:
            session.commit()  # the claim must be durable before calling the provider
        except IntegrityError:
            session.rollback()
            return None
        return fila

    def _parametros(self, cita: Cita) -> list[str]:
        fecha, hora = fecha_hora_local(cita.inicio_utc, self._s.timezone)
        return [
            primer_nombre(cita.paciente_nombre),
            fecha,
            hora,
            cita.sede,
            self._s.clinica_telefono_contacto or "",
        ]

    # ---- crash recovery ---------------------------------------------------

    def _marcar_pendientes_viejos(self, session: Session, ahora: datetime) -> int:
        limite = ahora - timedelta(minutes=self._s.pending_alerta_minutos)
        filas = session.scalars(
            select(RecordatorioEnviado).where(
                RecordatorioEnviado.estado == EstadoRecordatorio.PENDING,
                RecordatorioEnviado.creado_en < limite,
                RecordatorioEnviado.error_codigo.is_(None),
            )
        ).all()
        for fila in filas:
            fila.error_codigo = CODIGO_REVISION
            logger.error(
                "ALERT stale pending reminder needs manual review cita=%s tipo=%s canal=%s",
                fila.cita_id,
                fila.tipo,
                fila.canal,
            )
        if filas:
            session.commit()
        return len(filas)
