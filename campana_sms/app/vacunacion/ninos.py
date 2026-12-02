"""Children to remind: PyM capitated + ACTIVO, born in the last 6 years, with an email on file."""

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Engine, bindparam, text

from app.candidatos import _como_fecha
from app.eps import nombre_eps

_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")

_SQL_NINOS = text(
    """
    SELECT DISTINCT u.IdUsuario, u.Primer_nombre, u.Fecha_nacimient,
           u.email AS email, u.`CorreoElectrónico` AS correo, k.Cod_entidad AS eps
    FROM usuariosporcontrato upc
    JOIN contratos k ON k.idContrato = upc.idContrato
    JOIN usuarios u ON u.`Identificación_usuario` = upc.NoDocumento
    WHERE upc.idContrato IN :contratos AND u.Estado = 'ACTIVO' AND u.Fecha_nacimient >= :desde
    """
).bindparams(bindparam("contratos", expanding=True))


@dataclass(frozen=True)
class Nino:
    id_usuario: int
    primer_nombre: str
    nacimiento: date
    correo: str | None
    eps: str = "SIN EPS"  # display name, see app.eps


def correo_valido(*valores: str | None) -> str | None:
    for valor in valores:
        correo = (valor or "").strip().lower()
        if _EMAIL.match(correo):
            return correo
    return None


def seleccionar_ninos(engine: Engine, contratos: list[int], hoy: date) -> list[Nino]:
    desde = date(hoy.year - 6, hoy.month, min(hoy.day, 28))
    with engine.connect() as conn:
        filas = conn.execute(_SQL_NINOS, {"contratos": contratos, "desde": desde}).mappings()
        ninos: dict[int, Nino] = {}
        for f in filas:
            nacimiento = _como_fecha(f["Fecha_nacimient"])
            if nacimiento is None or nacimiento > hoy or int(f["IdUsuario"]) in ninos:
                continue
            nombre = (f["Primer_nombre"] or "").split()
            ninos[int(f["IdUsuario"])] = Nino(
                id_usuario=int(f["IdUsuario"]),
                primer_nombre=nombre[0].capitalize() if nombre else "",
                nacimiento=nacimiento,
                correo=correo_valido(f["email"], f["correo"]),
                eps=nombre_eps(f["eps"]),
            )
    return list(ninos.values())
