"""Daily statistics email of the vaccination reminders, pivoted by PyM EPS.

Rows: every vaccine/dose of the schedule (an email for a milestone counts once for each
vaccine it lists). Columns: each PyM EPS (app.eps.EPS_PYM) plus a total. Only counts, no
patient data.
"""

import html
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.config import Settings
from app.eps import EPS_PYM
from app.vacunacion.correo import ClienteCorreoBrevo, Correo, _banner, fecha_larga
from app.vacunacion.esquema import ESQUEMA

logger = logging.getLogger(__name__)

_TH = "padding:6px 8px;border:1px solid #d9e2ec;background:#1f4e78;color:#fff;text-align:left"
_TD = "padding:6px 8px;border:1px solid #d9e2ec"
_NUM = _TD + ";text-align:right"


@dataclass(frozen=True)
class Estadisticas:
    dia: date
    correos: Counter  # (hito, eps) -> successful emails
    fallidos: int
    columnas: list[str]  # EPS columns, PyM EPS first

    def total(self, eps: str | None = None) -> int:
        return sum(n for (_, e), n in self.correos.items() if eps is None or e == eps)


def calcular(envios: list[tuple[str, str, bool]], dia: date) -> Estadisticas:
    correos = Counter((hito, eps) for hito, eps, ok in envios if ok)
    extra = sorted({eps for _, eps in correos} - set(EPS_PYM.values()))
    return Estadisticas(
        dia=dia,
        correos=correos,
        fallidos=sum(1 for _, _, ok in envios if not ok),
        columnas=list(EPS_PYM.values()) + extra,
    )


def construir(
    est: Estadisticas, cabecera_url: str | None = None, pie_url: str | None = None
) -> Correo:
    e = html.escape
    total = est.total()
    asunto = (
        f"Vacunación PAI – correos enviados – {fecha_larga(est.dia)} de {est.dia.year} – {total}"
    )
    encabezado = "".join(f'<th style="{_TH}">{e(c)}</th>' for c in est.columnas)
    filas = []
    for hito in ESQUEMA:
        for vacuna in hito.vacunas:
            celdas = "".join(
                f'<td style="{_NUM}">{est.correos[(hito.clave, c)]}</td>' for c in est.columnas
            )
            suma = sum(est.correos[(hito.clave, c)] for c in est.columnas)
            filas.append(
                f'<tr><td style="{_TD}">{e(hito.edad)}</td><td style="{_TD}">{e(vacuna.nombre)}</td>'
                f'<td style="{_TD}">{e(vacuna.dosis)}</td>{celdas}'
                f'<td style="{_NUM}"><b>{suma}</b></td></tr>'
            )
    totales = "".join(f'<td style="{_NUM}"><b>{est.total(c)}</b></td>' for c in est.columnas)
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933;max-width:760px">
{_banner(cabecera_url, "IPS SISM - Programa Ampliado de Inmunizaciones")}
<div style="padding:0 8px">
<p>Reporte de recordatorios de vacunación enviados el <b>{e(fecha_larga(est.dia))} de {est.dia.year}</b>
a las familias de niños capitados PyM.</p>
<p style="font-size:18px;margin:8px 0"><b>Correos enviados: {total}</b>
{"".join(f" &nbsp;·&nbsp; {e(c)}: <b>{est.total(c)}</b>" for c in est.columnas)}</p>
<p>Correos que fallaron: <b>{est.fallidos}</b></p>
<table style="border-collapse:collapse;margin:10px 0">
<tr><th style="{_TH}">Edad</th><th style="{_TH}">Vacuna</th><th style="{_TH}">Dosis</th>{encabezado}<th style="{_TH}">Total</th></tr>
{"".join(filas)}
<tr><td style="{_TD}" colspan="3"><b>Correos enviados</b></td>{totales}<td style="{_NUM}"><b>{total}</b></td></tr>
</table>
<p style="color:#52606d;font-size:12px">Cada correo corresponde a una edad del esquema e incluye todas sus
vacunas; por eso un correo suma en cada vacuna de su edad. La fila "Correos enviados" cuenta correos.</p>
</div>
{_banner(pie_url, "IPS SISM - Cra 19 #26B-53, Los Naranjos")}
</div>"""
    lineas = [f"Correos de vacunación enviados el {fecha_larga(est.dia)}: {total}"]
    lineas += [f"  {c}: {est.total(c)}" for c in est.columnas]
    lineas.append(f"Fallidos: {est.fallidos}")
    for hito in ESQUEMA:
        n = {c: est.correos[(hito.clave, c)] for c in est.columnas}
        if any(n.values()):
            detalle = ", ".join(f"{c} {v}" for c, v in n.items())
            lineas.append(f"- {hito.edad}: {detalle}")
    return Correo(asunto, cuerpo, "\n".join(lineas))


def enviar_reporte_del_dia(
    settings: Settings, registro, cliente: ClienteCorreoBrevo, ahora: datetime
) -> str:
    """Send the stats of ``ahora``'s local day once. Returns sent|skipped|failed|dry_run."""
    zona = ZoneInfo(settings.timezone)
    dia = ahora.astimezone(zona).date()
    if registro.reporte_enviado(dia):
        logger.info("vaccination stats for %s already sent", dia)
        return "skipped"
    inicio = datetime.combine(dia, time.min, tzinfo=zona).astimezone(UTC)
    est = calcular(registro.envios_entre(inicio, inicio + timedelta(days=1)), dia)
    if settings.reporte_solo_con_envios and est.total() == 0 and est.fallidos == 0:
        logger.info("vaccination stats for %s skipped: no emails", dia)
        return "skipped"
    try:
        destinatarios = settings.destinatarios_reporte
        if not destinatarios:
            raise ValueError("no recipients (destinatarios.txt missing or empty)")
        correo = construir(
            est, settings.vacunacion_img_cabecera_url, settings.vacunacion_img_pie_url
        )
        resultado = cliente.enviar(destinatarios, correo)
    except Exception as exc:
        logger.error("ALERT vaccination stats for %s NOT sent: %s", dia, exc)
        return "failed"
    if resultado.dry_run:
        logger.info("DRY_RUN vaccination stats for %s not sent: total=%d", dia, est.total())
        return "dry_run"
    if not resultado.ok:
        logger.error("ALERT vaccination stats for %s NOT sent: %s", dia, resultado.error)
        return "failed"
    registro.marcar_reporte(dia, ahora)
    logger.info(
        "vaccination stats for %s sent to %d recipients: total=%d",
        dia,
        len(destinatarios),
        est.total(),
    )
    return "sent"
