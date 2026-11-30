"""Completed attentions for a date, read from the DNA Plus MySQL database.

Joins (verified against production with aggregate counts, 100% match):
    agenda.idusuario -> usuarios.IdUsuario
    agenda.idmedico  -> empleados.Código_empleado
    agenda.IdSede    -> sedes.IdSede
    agenda.Entidad   -> contratos.idContrato -> contratos.Cod_entidad
                     -> tventidades.Codigo (NombreEntidad)
    agenda.TipoCita  (CUPS code) -> tipoconsultas.CUPS (Tipo_Consulta, the clinic's name)
    (entidades_adm does not match: its codes carry regime suffixes, e.g. 'EPS037 SUBSIDIADO')

Only non-clinical columns are selected (Ley 1581): no diagnosis, reason for
visit or any clinical-history data.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine, text

ESTADO_ATENDIDO = "Atendido"
ESTADO_CUMPLIDA = "Cumplida"  # appointment activated (patient arrived), not closed as attended

_SQL_ATENCIONES = text(
    """
    SELECT a.idhora                    AS hora,
           u.`Tipo_identificación`     AS tipo_documento,
           u.`Identificación_usuario`  AS documento,
           u.Primer_nombre, u.Segundo_nombre, u.Primer_apellido, u.Segundo_apellido,
           e.Nombre_empleado           AS medico,
           s.Sede                      AS sede,
           te.NombreEntidad            AS entidad,
           COALESCE(tc.nombre, a.TipoCita) AS tipo_cita
    FROM agenda a
    LEFT JOIN usuarios u       ON u.IdUsuario = a.idusuario
    LEFT JOIN empleados e      ON e.`Código_empleado` = a.idmedico
    LEFT JOIN sedes s          ON s.IdSede = a.IdSede
    LEFT JOIN contratos c      ON c.idContrato = a.Entidad
    LEFT JOIN tventidades te   ON te.Codigo = c.Cod_entidad
    -- tipoconsultas has duplicated CUPS codes: one name per code so rows are never multiplied
    LEFT JOIN (SELECT CUPS, MAX(Tipo_Consulta) AS nombre FROM tipoconsultas GROUP BY CUPS) tc
                               ON tc.CUPS = a.TipoCita
    WHERE a.fecha_cita = :fecha AND a.Estado = :estado
    ORDER BY a.idhora, e.Nombre_empleado
    """
)

_SQL_CONTAR_ESTADO = text(
    "SELECT COUNT(*) FROM agenda a WHERE a.fecha_cita = :fecha AND a.Estado = :estado"
)

SIN_DATO = "(sin dato)"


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
class DatosDia:
    fecha: date
    atenciones: list[Atencion]
    activadas_sin_cerrar: int  # 'Cumplida' appointments at query time


def _limpio(valor: object) -> str:
    texto = " ".join(str(valor).split()) if valor is not None else ""
    return texto or SIN_DATO


def _nombre(*partes: object) -> str:
    return " ".join(" ".join(str(p).split()) for p in partes if p and str(p).strip()) or SIN_DATO


class RepositorioAtenciones:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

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
            cumplidas = conn.execute(
                _SQL_CONTAR_ESTADO, {"fecha": fecha, "estado": ESTADO_CUMPLIDA}
            ).scalar_one()
        return DatosDia(fecha=fecha, atenciones=atenciones, activadas_sin_cerrar=cumplidas)
