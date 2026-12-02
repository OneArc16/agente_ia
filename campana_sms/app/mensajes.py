"""SMS templates per life course (GSM-7, at most 160 characters).

Minors' phones usually belong to the guardian, so those messages address the adult.
Older adults are addressed as "usted".
"""

from app.texto import MAX_SMS, a_gsm7

DIRECCION = "CRA 19 #26B-53 Los Naranjos"

_MENOR = (
    "Hola, IPS SISM invita a {nombre} a su Valoracion Integral de su Salud. "
    "Agende su cita en " + DIRECCION + ". Cuidamos su crecimiento."
)
_ADULTO = (
    "Hola {nombre}, IPS SISM te invita a tu Valoracion Integral de su Salud. "
    "Agenda tu cita en " + DIRECCION + ". Tu salud es primero."
)
_MAYOR = (
    "Hola {nombre}, IPS SISM le invita a su Valoracion Integral de su Salud. "
    "Agende su cita en " + DIRECCION + ". Le esperamos."
)

PLANTILLAS = {
    "primera_infancia": _MENOR,
    "infancia": _MENOR,
    "adolescencia": _MENOR,
    "juventud": _ADULTO,
    "adultez": _ADULTO,
    "vejez": _MAYOR,
}


def mensaje(curso: str, nombre: str) -> str:
    """Rendered GSM-7 message; the name is shortened if needed so it always fits one SMS."""
    plantilla = PLANTILLAS[curso]
    nombre = a_gsm7(nombre).upper()
    # measure with a 1-char placeholder: an empty name would collapse two spaces into one
    espacio = MAX_SMS - len(a_gsm7(plantilla.format(nombre="X"))) + 1
    if not nombre:  # no first name on file: keep the message natural
        plantilla = plantilla.replace("Hola {nombre}, ", "Hola, ").replace(
            "invita a {nombre} a", "invita a su hijo o hija a"
        )
    return a_gsm7(plantilla.format(nombre=nombre[: max(espacio, 0)]))
