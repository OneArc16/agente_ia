"""Patients to invite: PyM capitated + ACTIVO, with email, without a valoración integral this year
and without a scheduled general medicine (890201) appointment.

Valoración integral = consultas.Codigo_Tipo_consulta '890201' AND Finalidad_consulta '11',
linked consultas.No_interno -> factura.No_interno -> factura.IdUsuario. Read-only, portable SQL.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Engine, bindparam, text

from app.eps import nombre_eps
from app.sms import movil_co

_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")

_SQL_CAPITADOS = text(
    """
    SELECT DISTINCT u.IdUsuario, u.Primer_nombre, u.Primer_apellido, u.Fecha_nacimient,
           u.email AS email, u.`CorreoElectrónico` AS correo, k.Cod_entidad AS eps,
           u.`Teléfono` AS telefono, u.Celular AS celular
    FROM usuariosporcontrato upc
    JOIN contratos k ON k.idContrato = upc.idContrato
    JOIN usuarios u ON u.`Identificación_usuario` = upc.NoDocumento
    WHERE upc.idContrato IN :contratos AND u.Estado = 'ACTIVO'
    """
).bindparams(bindparam("contratos", expanding=True))

_SQL_CON_VALORACION = text(
    """
    SELECT DISTINCT f.IdUsuario
    FROM consultas k
    JOIN factura f ON f.No_interno = k.No_interno
    WHERE k.Codigo_Tipo_consulta = '890201' AND k.Finalidad_consulta = '11'
      AND k.`Fecha_atención` >= :desde
    """
)

# Scheduled (not yet attended) general medicine appointment from today on: stop inviting.
_SQL_CON_CITA = text(
    """
    SELECT DISTINCT idusuario FROM agenda
    WHERE TipoCita = '890201' AND Estado = 'Asignada' AND fecha_cita >= :hoy
    """
)

# Free general medicine slots in a date window (capacity-based daily volume).
_SQL_CUPOS_LIBRES = text(
    """
    SELECT COUNT(*) FROM agenda
    WHERE TipoCita = '890201' AND Estado = 'Sin asignar'
      AND fecha_cita >= :desde AND fecha_cita < :hasta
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
class Paciente:
    id_usuario: int
    nombre: str  # first name + first surname ("Ana Pérez"), easier to identify
    curso: str
    correo: str
    eps: str
    apellido: str = ""  # first surname, capitalized (family greeting)
    nacimiento: date | None = None  # birthday month schedules the first invitation
    telefono: str | None = None  # Colombian mobile 57XXXXXXXXXX (Teléfono, else Celular)


@dataclass(frozen=True)
class Seleccion:
    pacientes: list[Paciente]
    capitados: int
    con_valoracion: int
    sin_correo: int
    con_cita: int = 0
    sin_correo_lista: tuple = ()  # Paciente without a valid email (correo=""), for SMS


def edad(nacimiento: date, hoy: date) -> int:
    return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))


def curso_de_vida(nacimiento: date, hoy: date) -> str | None:
    anios = edad(nacimiento, hoy)
    return None if anios < 0 else next(n for limite, n in CURSOS if anios <= limite)


def nombre_corto(primer_nombre: str | None, primer_apellido: str | None) -> str:
    """'MARIA JOSE', 'DE LA HOZ' -> 'Maria De La Hoz': first given name + first surname."""
    nombre = (primer_nombre or "").split()
    apellido = " ".join((primer_apellido or "").split())
    partes = [nombre[0]] if nombre else []
    if apellido:
        partes.append(apellido)
    return " ".join(p.capitalize() for p in " ".join(partes).split())


def correo_valido(*valores: str | None) -> str | None:
    for valor in valores:
        correo = (valor or "").strip().lower()
        if _EMAIL.match(correo):
            return correo
    return None


def _fecha(valor) -> date | None:
    if valor is None:
        return None
    dia = valor.date() if hasattr(valor, "date") and callable(valor.date) else valor
    if isinstance(dia, str):
        try:
            dia = date.fromisoformat(dia[:10])
        except ValueError:
            return None
    return dia if isinstance(dia, date) and dia.year >= 1900 else None


def seleccionar(engine: Engine, contratos: list[int], hoy: date) -> Seleccion:
    desde = date(hoy.year, 1, 1)  # user rule: valoración integral counts for the current year
    with engine.connect() as conn:
        filas = conn.execute(_SQL_CAPITADOS, {"contratos": contratos}).mappings().all()
        con_vi = set(conn.execute(_SQL_CON_VALORACION, {"desde": desde}).scalars())
        con_cita = {
            int(x)
            for x in conn.execute(_SQL_CON_CITA, {"hoy": hoy}).scalars()
            if str(x or "").strip().isdigit()
        }
    pacientes: list[Paciente] = []
    sin_correo: list[Paciente] = []
    vistos: set[int] = set()
    n_vi = n_sin_correo = n_cita = 0
    for f in filas:
        id_usuario = int(f["IdUsuario"])
        if id_usuario in vistos:
            continue
        vistos.add(id_usuario)
        if id_usuario in con_vi:
            n_vi += 1
            continue
        if id_usuario in con_cita:
            n_cita += 1
            continue
        nacimiento = _fecha(f["Fecha_nacimient"])
        curso = curso_de_vida(nacimiento, hoy) if nacimiento and nacimiento <= hoy else None
        correo = correo_valido(f["email"], f["correo"])
        if correo is None:
            n_sin_correo += 1
        if curso is None:
            continue
        paciente = Paciente(
            id_usuario=id_usuario,
            nombre=nombre_corto(f["Primer_nombre"], f["Primer_apellido"]),
            curso=curso,
            correo=correo or "",
            eps=nombre_eps(f["eps"]),
            apellido=nombre_corto(None, f["Primer_apellido"]),
            nacimiento=nacimiento,
            telefono=movil_co(f.get("telefono")) or movil_co(f.get("celular")),
        )
        (pacientes if correo else sin_correo).append(paciente)
    return Seleccion(pacientes, len(vistos), n_vi, n_sin_correo, n_cita, tuple(sin_correo))


def cupos_libres(engine: Engine, hoy: date, dias: int) -> int:
    """Free 890201 slots from today through the next ``dias`` days (today included)."""
    with engine.connect() as conn:
        return int(
            conn.execute(
                _SQL_CUPOS_LIBRES, {"desde": hoy, "hasta": hoy + timedelta(days=dias)}
            ).scalar()
            or 0
        )
