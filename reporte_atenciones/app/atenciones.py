"""Completed attentions for a date, read from the DNA Plus MySQL database.

Joins (verified against production with aggregate counts, 100% match):
    agenda.idusuario -> usuarios.IdUsuario
    agenda.idmedico  -> empleados.Código_empleado
    agenda.IdSede    -> sedes.IdSede
    agenda.Entidad   -> contratos.idContrato -> contratos.Cod_entidad
                     -> tventidades.Codigo (NombreEntidad)
    fallback entity: usuarios.Codigo_eps -> tventidades.Codigo (patient's EPS). 'Asignada'
                     rows rarely carry agenda.Entidad; the patient EPS matches the contract
                     entity in 99.9% of attended rows. 'Sin asignar' slots have no patient.
    agenda.TipoCita  (CUPS code) -> tipoconsultas.CUPS (Tipo_Consulta, the clinic's name)
    (entidades_adm does not match: its codes carry regime suffixes, e.g. 'EPS037 SUBSIDIADO')

Only non-clinical columns are selected (Ley 1581): no diagnosis, reason for
visit or any clinical-history data.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine, bindparam, text

ESTADO_ATENDIDO = "Atendido"
ESTADO_CUMPLIDA = "Cumplida"  # activated (patient arrived) but not attended
ESTADO_ASIGNADA = "Asignada"  # booked, patient did not show up (no-show)
ESTADO_SIN_ASIGNAR = "Sin asignar"  # free slot
ESTADOS_DETALLE = (ESTADO_ATENDIDO, ESTADO_ASIGNADA, ESTADO_CUMPLIDA, ESTADO_SIN_ASIGNAR)

_SQL_ATENCIONES = text(
    """
    SELECT a.idhora                    AS hora,
           u.`Tipo_identificación`     AS tipo_documento,
           u.`Identificación_usuario`  AS documento,
           u.Primer_nombre, u.Segundo_nombre, u.Primer_apellido, u.Segundo_apellido,
           e.Nombre_empleado           AS medico,
           s.Sede                      AS sede,
           COALESCE(te.NombreEntidad, tp.NombreEntidad) AS entidad,
           COALESCE(tc.nombre, a.TipoCita) AS tipo_cita
    FROM agenda a
    LEFT JOIN usuarios u       ON u.IdUsuario = a.idusuario
    LEFT JOIN empleados e      ON e.`Código_empleado` = a.idmedico
    LEFT JOIN sedes s          ON s.IdSede = a.IdSede
    LEFT JOIN contratos c      ON c.idContrato = a.Entidad
    LEFT JOIN tventidades te   ON te.Codigo = c.Cod_entidad
    LEFT JOIN tventidades tp   ON tp.Codigo = u.Codigo_eps
    -- tipoconsultas has duplicated CUPS codes: one name per code so rows are never multiplied
    LEFT JOIN (SELECT CUPS, MAX(Tipo_Consulta) AS nombre FROM tipoconsultas GROUP BY CUPS) tc
                               ON tc.CUPS = a.TipoCita
    WHERE a.fecha_cita = :fecha AND a.Estado = :estado
    ORDER BY a.idhora, e.Nombre_empleado
    """
)

_SQL_CONTEOS = text(
    """
    SELECT a.Estado                                     AS estado,
           e.Nombre_empleado                            AS medico,
           COALESCE(te.NombreEntidad, tp.NombreEntidad) AS entidad,
           COUNT(*)                                     AS cantidad
    FROM agenda a
    LEFT JOIN empleados e      ON e.`Código_empleado` = a.idmedico
    LEFT JOIN contratos c      ON c.idContrato = a.Entidad
    LEFT JOIN tventidades te   ON te.Codigo = c.Cod_entidad
    LEFT JOIN usuarios u       ON u.IdUsuario = a.idusuario
    LEFT JOIN tventidades tp   ON tp.Codigo = u.Codigo_eps
    WHERE a.fecha_cita = :fecha AND a.Estado IN :estados
    GROUP BY a.Estado, e.Nombre_empleado, COALESCE(te.NombreEntidad, tp.NombreEntidad)
    """
).bindparams(bindparam("estados", expanding=True))

SIN_DATO = "(sin dato)"
SIN_ENTIDAD_LIBRES = "Sin entidad (cupos libres)"


@dataclass(frozen=True)
class Atencion:
    hora: str
    tipo_documento: str
    documento: str
    paciente: str
    medico: str
    sede: str
    entidad: str
    tipo_cita: str


@dataclass(frozen=True)
class ConteoEstado:
    estado: str
    medico: str
    entidad: str
    cantidad: int


@dataclass(frozen=True)
class DatosDia:
    fecha: date
    atenciones: list[Atencion]
    conteos: tuple[ConteoEstado, ...] = ()  # all agenda rows of the day by state/doctor/entity

    def total_estado(self, estado: str) -> int:
        return sum(c.cantidad for c in self.conteos if c.estado == estado)

    @property
    def activadas_sin_cerrar(self) -> int:
        return self.total_estado(ESTADO_CUMPLIDA)


def _limpio(valor: object) -> str:
    texto = " ".join(str(valor).split()) if valor is not None else ""
    return texto or SIN_DATO


def _nombre(*partes: object) -> str:
    return " ".join(" ".join(str(p).split()) for p in partes if p and str(p).strip()) or SIN_DATO


class RepositorioAtenciones:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def hay_atenciones(self, fecha: date) -> bool:
        """True if at least one appointment of ``fecha`` was attended (cheap check)."""
        with self._engine.connect() as conn:
            fila = conn.execute(
                text("SELECT 1 FROM agenda WHERE fecha_cita = :fecha AND Estado = :estado LIMIT 1"),
                {"fecha": fecha, "estado": ESTADO_ATENDIDO},
            ).first()
        return fila is not None

    def datos_del_dia(self, fecha: date) -> DatosDia:
        with self._engine.connect() as conn:
            filas = conn.execute(
                _SQL_ATENCIONES, {"fecha": fecha, "estado": ESTADO_ATENDIDO}
            ).mappings()
            atenciones = [
                Atencion(
                    hora=_limpio(f["hora"]),
                    tipo_documento=_limpio(f["tipo_documento"]),
                    documento=_limpio(f["documento"]),
                    paciente=_nombre(
                        f["Primer_nombre"],
                        f["Segundo_nombre"],
                        f["Primer_apellido"],
                        f["Segundo_apellido"],
                    ),
                    medico=_limpio(f["medico"]),
                    sede=_limpio(f["sede"]),
                    entidad=_limpio(f["entidad"]),
                    tipo_cita=_limpio(f["tipo_cita"]),
                )
                for f in filas
            ]
            conteos = tuple(
                ConteoEstado(
                    estado=f["estado"],
                    medico=_limpio(f["medico"]),
                    entidad=(
                        _limpio(f["entidad"])
                        if f["entidad"] or f["estado"] != ESTADO_SIN_ASIGNAR
                        else SIN_ENTIDAD_LIBRES
                    ),
                    cantidad=int(f["cantidad"]),
                )
                for f in conn.execute(
                    _SQL_CONTEOS, {"fecha": fecha, "estados": list(ESTADOS_DETALLE)}
                ).mappings()
            )
        return DatosDia(fecha=fecha, atenciones=atenciones, conteos=conteos)
