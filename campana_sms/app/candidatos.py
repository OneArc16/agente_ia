"""Patients to invite to the Valoración Integral (read-only queries, portable SQL).

Population (user rules, see odd/tasks/campana-sms.md S3):
    usuariosporcontrato.idContrato IN (PyM capitated contracts)
    joined to usuarios by NoDocumento = Identificación_usuario, usuarios.Estado = 'ACTIVO'
Excluded: patients with a valoración integral since ``desde``:
    consultas.Codigo_Tipo_consulta = '890201' AND Finalidad_consulta = '11'
    linked consultas.No_interno -> factura.No_interno -> factura.IdUsuario
Age, life course and mobile validation are computed in Python.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine, bindparam, text

from app.texto import movil_co

CUPS_MEDICINA_GENERAL = "890201"
FINALIDAD_VALORACION_INTEGRAL = "11"

_SQL_CAPITADOS = text(
    """
    SELECT DISTINCT u.IdUsuario, u.Primer_nombre, u.Fecha_nacimient, u.`Teléfono` AS telefono
    FROM usuariosporcontrato upc
    JOIN usuarios u ON u.`Identificación_usuario` = upc.NoDocumento
    WHERE upc.idContrato IN :contratos AND u.Estado = 'ACTIVO'
    """
).bindparams(bindparam("contratos", expanding=True))

_SQL_CON_VALORACION = text(
    """
    SELECT DISTINCT f.IdUsuario
    FROM consultas k
    JOIN factura f ON f.No_interno = k.No_interno
    WHERE k.Codigo_Tipo_consulta = :cups AND k.Finalidad_consulta = :finalidad
      AND k.`Fecha_atención` >= :desde
    """
)

# Resolución 3280 de 2018 life courses (age in completed years).
CURSOS = (
    (5, "primera_infancia"),
    (11, "infancia"),
    (17, "adolescencia"),
    (28, "juventud"),
    (59, "adultez"),
    (200, "vejez"),
)


@dataclass(frozen=True)
class Candidato:
    id_usuario: int
    primer_nombre: str
    curso: str
    telefono: str  # 57XXXXXXXXXX


@dataclass(frozen=True)
class Seleccion:
    candidatos: list[Candidato]
    capitados: int
    con_valoracion: int
    sin_movil: int
    sin_fecha_nacimiento: int


def edad(nacimiento: date, hoy: date) -> int:
    return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))


def curso_de_vida(nacimiento: date, hoy: date) -> str | None:
    anios = edad(nacimiento, hoy)
    if anios < 0:
        return None
    return next(nombre for limite, nombre in CURSOS if anios <= limite)


def _como_fecha(valor) -> date | None:
    if valor is None:
        return None
    fecha = valor.date() if hasattr(valor, "date") and callable(valor.date) else valor
    if isinstance(fecha, str):
        try:
            fecha = date.fromisoformat(fecha[:10])
        except ValueError:
            return None
    return fecha if isinstance(fecha, date) and fecha.year >= 1900 else None


def seleccionar(engine: Engine, contratos: list[int], desde: date, hoy: date) -> Seleccion:
    with engine.connect() as conn:
        capitados = conn.execute(_SQL_CAPITADOS, {"contratos": contratos}).mappings().all()
        con_vi = set(
            conn.execute(
                _SQL_CON_VALORACION,
                {
                    "cups": CUPS_MEDICINA_GENERAL,
                    "finalidad": FINALIDAD_VALORACION_INTEGRAL,
                    "desde": desde,
                },
            ).scalars()
        )
    candidatos: list[Candidato] = []
    vistos: set[int] = set()
    n_vi = n_sin_movil = n_sin_fecha = 0
    for fila in capitados:
        id_usuario = int(fila["IdUsuario"])
        if id_usuario in vistos:
            continue
        vistos.add(id_usuario)
        if id_usuario in con_vi:
            n_vi += 1
            continue
        nacimiento = _como_fecha(fila["Fecha_nacimient"])
        curso = curso_de_vida(nacimiento, hoy) if nacimiento and nacimiento <= hoy else None
        if curso is None:
            n_sin_fecha += 1
            continue
        telefono = movil_co(fila["telefono"])
        if telefono is None:
            n_sin_movil += 1
            continue
        nombre = (fila["Primer_nombre"] or "").split()
        candidatos.append(
            Candidato(id_usuario, nombre[0].upper() if nombre else "", curso, telefono)
        )
    return Seleccion(candidatos, len(vistos), n_vi, n_sin_movil, n_sin_fecha)
