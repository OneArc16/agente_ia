"""Children to remind: PyM capitated + ACTIVO, young enough for some schedule milestone."""

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine, bindparam, text

from app.candidatos import _como_fecha
from app.eps import nombre_eps
from app.texto import movil_co
from app.vacunacion.esquema import EDAD_MAXIMA_ANIOS

_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")

_SQL_NINOS = text(
    """
    SELECT DISTINCT u.IdUsuario, u.Primer_nombre, u.Primer_apellido, u.Fecha_nacimient,
           u.email AS email, u.`CorreoElectrónico` AS correo, k.Cod_entidad AS eps,
           u.`Teléfono` AS telefono, u.Celular AS celular
    FROM usuariosporcontrato upc
    JOIN contratos k ON k.idContrato = upc.idContrato
    JOIN usuarios u ON u.`Identificación_usuario` = upc.NoDocumento
    WHERE upc.idContrato IN :contratos AND u.Estado = 'ACTIVO' AND u.Fecha_nacimient >= :desde
    """
).bindparams(bindparam("contratos", expanding=True))


@dataclass(frozen=True)
class Nino:
    id_usuario: int
    nombre: str  # first name + first surname ("Tomas Perez"), easier to identify
    nacimiento: date
    correo: str | None
    eps: str = "SIN EPS"  # display name, see app.eps
    telefono: str | None = None  # Colombian mobile 57XXXXXXXXXX (Teléfono, else Celular)
    primer_nombre: str = ""  # first given name only (SMS)


def nombre_corto(primer_nombre: str | None, primer_apellido: str | None) -> str:
    """'MARIA JOSE', 'DE LA HOZ' -> 'Maria De La Hoz': first given name + first surname."""
    nombre = (primer_nombre or "").split()
    apellido = " ".join((primer_apellido or "").split())
    partes = ([nombre[0]] if nombre else []) + ([apellido] if apellido else [])
    return " ".join(p.capitalize() for p in " ".join(partes).split())


def correo_valido(*valores: str | None) -> str | None:
    for valor in valores:
        correo = (valor or "").strip().lower()
        if _EMAIL.match(correo):
            return correo
    return None


def seleccionar_ninos(engine: Engine, contratos: list[int], hoy: date) -> list[Nino]:
    # one extra year keeps the last milestone's reminder window inside the selection
    desde = date(hoy.year - EDAD_MAXIMA_ANIOS - 1, hoy.month, min(hoy.day, 28))
    with engine.connect() as conn:
        filas = conn.execute(_SQL_NINOS, {"contratos": contratos, "desde": desde}).mappings()
        ninos: dict[int, Nino] = {}
        for f in filas:
            nacimiento = _como_fecha(f["Fecha_nacimient"])
            if nacimiento is None or nacimiento > hoy or int(f["IdUsuario"]) in ninos:
                continue
            ninos[int(f["IdUsuario"])] = Nino(
                id_usuario=int(f["IdUsuario"]),
                nombre=nombre_corto(f["Primer_nombre"], f["Primer_apellido"]),
                nacimiento=nacimiento,
                correo=correo_valido(f["email"], f["correo"]),
                eps=nombre_eps(f["eps"]),
                telefono=movil_co(f["telefono"]) or movil_co(f["celular"]),
                primer_nombre=nombre_corto(f["Primer_nombre"], None),
            )
    return list(ninos.values())
