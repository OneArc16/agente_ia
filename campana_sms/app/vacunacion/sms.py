"""Compact vaccination SMS (GSM-7, one SMS of at most 160 characters).

Sent to children due for a milestone whose family has no valid email, or whose reminder email
bounced. The name is shortened when needed so the message always fits one SMS.
"""

from datetime import date

from app.texto import MAX_SMS, a_gsm7
from app.vacunacion.esquema import Hito

_PLANTILLA = (
    "IPS SISM: a {nombre} le tocan las vacunas de los {edad} desde el {fecha}. "
    "Gratis en Cra 19 #26B-53 Los Naranjos, L-V 8-12 y 1-4pm. Traiga el carnet."
)


def mensaje_vacuna(nombre: str, hito: Hito, fecha: date) -> str:
    base = _PLANTILLA.format(nombre="{nombre}", edad=hito.edad, fecha=f"{fecha:%d/%m}")
    nombre = a_gsm7(nombre).upper() or "SU NIÑO O NIÑA"
    # measure with a 1-char name: an empty one would collapse two spaces into one
    espacio = MAX_SMS - len(a_gsm7(base.format(nombre="X"))) + 1
    return a_gsm7(base.format(nombre=nombre[: max(espacio, 0)].strip()))
