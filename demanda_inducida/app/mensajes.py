"""Induced-demand email per life course with a WhatsApp booking button ("Dar click aquí").

Three steps per year with different wording (invitation, reminder, last notice) and a family
version when several patients share one email address.
"""

import html
from dataclasses import dataclass
from urllib.parse import quote

from app.eps import NOMBRE_ASEGURADOR

DIRECCION = "Cra 19 #26B-53, Los Naranjos"
HORARIO_SEDE = (
    "lunes a jueves de 7:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:30 p. m.; "
    "viernes de 7:00 a. m. a 12:00 m. y de 1:00 p. m. a 4:00 p. m."
)
_CONFIANZA = {
    "familia": "Les escribimos porque IPS SISM es la IPS de atención primaria en salud de {quien}, asignada por su asegurador, {aseg}.",
    "tu": "Te escribimos porque IPS SISM es tu IPS de atención primaria en salud, asignada por tu asegurador, {aseg}.",
    "usted": "Le escribimos porque IPS SISM es su IPS de atención primaria en salud, asignada por su asegurador, {aseg}.",
}


@dataclass(frozen=True)
class Plantilla:
    asunto: str  # {nombre}
    saludo: str  # {nombre}
    cuerpo: str
    llamado: str  # line right above the button
    confianza: str = "usted"  # pronoun group of the trust line: familia | tu | usted


PLANTILLAS: dict[str, Plantilla] = {
    "primera_infancia": Plantilla(
        asunto="{nombre} merece crecer sano: agenda su Valoración Integral",
        saludo="Hola, familia de {nombre}:",
        cuerpo=(
            "Los primeros años son los más importantes para su crecimiento. En la Valoración "
            "Integral revisamos su peso, talla y desarrollo, su esquema de vacunas y su salud "
            "oral, y les damos recomendaciones para su alimentación y cuidado."
        ),
        llamado="Agenden su cita con AdrianaBOT, nuestro asistente virtual disponible 24/7:",
        confianza="familia",
    ),
    "infancia": Plantilla(
        asunto="Es momento del chequeo de {nombre}",
        saludo="Hola, familia de {nombre}:",
        cuerpo=(
            "En la etapa escolar es clave revisar a tiempo su crecimiento, visión, audición y "
            "salud oral, y detectar cualquier situación que afecte su aprendizaje. Su Valoración "
            "Integral de Salud lo acompaña a crecer sano y feliz."
        ),
        llamado="Agenden su cita con AdrianaBOT, nuestro asistente virtual disponible 24/7:",
        confianza="familia",
    ),
    "adolescencia": Plantilla(
        asunto="{nombre}, tu salud también es prioridad",
        saludo="Hola, {nombre} y familia:",
        cuerpo=(
            "La adolescencia trae muchos cambios, y está bien tener a quién preguntar. En tu "
            "Valoración Integral revisamos tu crecimiento y tus hábitos, y hablamos de bienestar "
            "emocional, alimentación y autocuidado, en un espacio de confianza."
        ),
        llamado="Agenda tu cita con AdrianaBOT, nuestro asistente virtual disponible 24/7:",
        confianza="tu",
    ),
    "juventud": Plantilla(
        asunto="{nombre}, regálate un chequeo este año",
        saludo="Hola, {nombre}:",
        cuerpo=(
            "Entre el estudio, el trabajo y todo lo demás, a veces la salud queda de último. En "
            "tu Valoración Integral revisamos tu estado general, presión arterial y peso, y te "
            "orientamos en salud sexual y reproductiva, bienestar emocional y hábitos "
            "saludables. Son unos minutos que valen la pena."
        ),
        llamado="Agenda tu cita con AdrianaBOT, nuestro asistente virtual disponible 24/7:",
        confianza="tu",
    ),
    "adultez": Plantilla(
        asunto="{nombre}, prevenir es la mejor forma de cuidarse",
        saludo="Hola, {nombre}:",
        cuerpo=(
            "Muchas enfermedades, como la hipertensión o la diabetes, no dan síntomas al "
            "principio. En su Valoración Integral revisamos su presión arterial, peso y factores "
            "de riesgo, y le orientamos sobre los exámenes de detección que le corresponden "
            "según su edad."
        ),
        llamado="Agende su cita con AdrianaBOT, nuestro asistente virtual disponible 24/7:",
    ),
    "vejez": Plantilla(
        asunto="{nombre}, le esperamos para cuidar su salud",
        saludo="Hola, {nombre}:",
        cuerpo=(
            "Su bienestar es muy importante para nosotros. En su Valoración Integral revisamos "
            "su presión, su movilidad, su memoria y sus medicamentos, para que siga disfrutando "
            "de una vida activa y tranquila."
        ),
        llamado="Agende su cita con AdrianaBOT, nuestro asistente virtual disponible 24/7 (si lo necesita, pídale ayuda a un familiar):",
    ),
}

_INFANTILES = {"primera_infancia", "infancia"}
ASUNTO_SIN_NOMBRE = "Su Valoración Integral de Salud del año en IPS SISM"

# Step 2 (reminder) and 3 (last notice): subject and opening line by pronoun group.
_ASUNTO_PASO = {
    2: (
        "Recordatorio: la Valoración Integral de {nombre} sigue pendiente",
        "Recordatorio: su Valoración Integral de Salud del año sigue pendiente",
    ),
    3: (
        "Último aviso del año: Valoración Integral de {nombre}",
        "Último aviso del año: su Valoración Integral de Salud",
    ),
}
_APERTURA_PASO = {
    2: {
        "familia": "Hace unas semanas les invitamos a la Valoración Integral de Salud de {quien} y aún está pendiente. Todavía están a tiempo.",
        "tu": "Hace unas semanas te invitamos a tu Valoración Integral de Salud de este año y aún está pendiente. ¡Todavía estás a tiempo!",
        "usted": "Hace unas semanas le invitamos a su Valoración Integral de Salud de este año y aún está pendiente. Todavía está a tiempo.",
    },
    3: {
        "familia": "Este es nuestro último recordatorio del año sobre la Valoración Integral de {quien}. No volveremos a escribirles por este tema.",
        "tu": "Este es nuestro último recordatorio del año sobre tu Valoración Integral. No volveremos a escribirte por este tema.",
        "usted": "Este es nuestro último recordatorio del año sobre su Valoración Integral. No volveremos a escribirle por este tema.",
    },
}
_CUERPO_FAMILIA = (
    "En la Valoración Integral revisamos el crecimiento y desarrollo de los niños, la salud de "
    "jóvenes y adultos, y los factores de riesgo de los mayores, con recomendaciones para cada "
    "etapa de la vida. Pueden agendar a todos en un solo mensaje."
)
_LLAMADO_FAMILIA = "Agenden sus citas con AdrianaBOT, nuestro asistente virtual disponible 24/7:"
_CONFIANZA_FAMILIA = (
    "Les escribimos porque IPS SISM es la IPS de atención primaria en salud de su familia, "
    "asignada por su asegurador, {aseg}."
)
_PREFIJO_FAMILIA = {1: "", 2: "Recordatorio: ", 3: "Último aviso del año: "}
TEXTO_BAJA = "No deseo recibir más invitaciones"


@dataclass(frozen=True)
class Correo:
    asunto: str
    html: str
    texto: str
    adjuntos: tuple[tuple[str, bytes], ...] = ()  # (file name, content)


def enlace_whatsapp(numero: str, texto: str) -> str:
    return f"https://wa.me/{numero}?text={quote(texto)}"


def _banner(url: str | None, alt: str) -> str:
    if not url:
        return ""
    return (
        f'<img src="{html.escape(url, quote=True)}" alt="{html.escape(alt, quote=True)}" width="600" '
        'style="display:block;width:100%;max-width:600px;height:auto;border:0">'
    )


def lista_nombres(nombres: list[str]) -> str:
    """['Ana', 'Luis', 'Eva'] -> 'Ana, Luis y Eva'."""
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _armar(
    asunto: str,
    saludo: str,
    parrafos: list[str],
    llamado: str,
    numero_whatsapp: str,
    texto_whatsapp: str,
    confianza: str,
    pregunta: str,
    cabecera_url: str | None,
    pie_url: str | None,
    enlace_reporte: str | None,
    enlace_baja: str | None,
) -> Correo:
    e = html.escape
    enlace = enlace_whatsapp(numero_whatsapp, texto_whatsapp)
    bloques = "\n".join(f"<p>{e(t)}</p>" for t in parrafos)
    cuerpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#1f2933;max-width:600px">
{_banner(cabecera_url, "IPS SISM - Su salud en buenas manos")}
<div style="padding:0 10px">
<p>{e(saludo)}</p>
{f'<p style="background:#eef4fb;border-left:4px solid #1f4e78;padding:8px 12px">{e(confianza)}</p>' if confianza else ""}
{bloques}
<p><b>{e(llamado)}</b></p>
<table role="presentation" cellspacing="0" cellpadding="0" style="margin:6px 0 18px"><tr>
<td style="border-radius:8px;background:#25D366">
<a href="{e(enlace, quote=True)}" target="_blank"
   style="display:inline-block;padding:14px 28px;font-size:17px;font-weight:bold;color:#ffffff;text-decoration:none;border-radius:8px">
Dar click aquí</a></td></tr></table>
<p style="color:#52606d;font-size:13px">Si el botón no funciona, escríbanos al WhatsApp
<b>+57 {e(numero_whatsapp[2:5])} {e(numero_whatsapp[5:8])} {e(numero_whatsapp[8:])}</b>.</p>
<p>También puede visitarnos en <b>IPS SISM: {e(DIRECCION)}</b>.<br>
<b>Horario de atención en nuestra sede:</b> {e(HORARIO_SEDE)}</p>
{f'<div style="margin:18px 0;padding:12px 14px;border:1px solid #f3c2c8;background:#fff5f6;border-radius:8px;font-size:14px">{e(pregunta)} <a href="{e(enlace_reporte, quote=True)}" style="color:#c8102e;font-weight:bold">Dé clic aquí</a> para cancelar el envío de las próximas invitaciones a este correo.</div>' if enlace_reporte else ""}
<p style="color:#9aa5b1;font-size:12px">IPS SISM · Ruta de Promoción y Mantenimiento de la Salud.
Este correo se envía a nuestros afiliados para invitarlos a su Valoración Integral de Salud del año.{f' <a href="{e(enlace_baja, quote=True)}" style="color:#7b8794">{TEXTO_BAJA}</a>.' if enlace_baja else ""}</p>
</div>
{_banner(pie_url, "IPS SISM - Cra 19 #26B-53, Los Naranjos")}
</div>"""
    texto = (
        f"{saludo}\n\n"
        + (f"{confianza}\n\n" if confianza else "")
        + "\n\n".join(parrafos)
        + f"\n\n{llamado}\n{enlace}\n\n"
        f"WhatsApp (AdrianaBOT, 24/7): +{numero_whatsapp}\nIPS SISM: {DIRECCION}\n"
        f"Horario de atención en nuestra sede: {HORARIO_SEDE}"
        + (
            f"\n\n{pregunta} Dé clic aquí para cancelar el envío de las próximas invitaciones: {enlace_reporte}"
            if enlace_reporte
            else ""
        )
        + (f"\n\n{TEXTO_BAJA}: {enlace_baja}" if enlace_baja else "")
    )
    return Correo(asunto, cuerpo, texto)


def construir_correo(
    curso: str,
    nombre: str,
    numero_whatsapp: str,
    texto_whatsapp: str,
    cabecera_url: str | None = None,
    pie_url: str | None = None,
    eps: str | None = None,
    enlace_reporte: str | None = None,
    paso: int = 1,
    enlace_baja: str | None = None,
) -> Correo:
    p = PLANTILLAS[curso]
    if nombre:
        saludo = p.saludo.format(nombre=nombre)
    else:  # no first name on file: neutral subject and greeting
        saludo = "Hola, familia:" if curso in _INFANTILES else "Hola:"
    if paso == 1:
        asunto = p.asunto.format(nombre=nombre) if nombre else ASUNTO_SIN_NOMBRE
    else:
        con_nombre, sin_nombre = _ASUNTO_PASO[paso]
        asunto = con_nombre.format(nombre=nombre) if nombre else sin_nombre
    # Wrong-recipient question names the patient so the reader can tell at a glance
    pregunta = f"¿No conoce a {nombre}?" if nombre else "¿Este correo no es para usted?"
    aseg = NOMBRE_ASEGURADOR.get(eps or "")
    quien = nombre or "su niño o niña"
    confianza = _CONFIANZA[p.confianza].format(quien=quien, aseg=aseg) if aseg else ""
    parrafos = [p.cuerpo]
    if paso > 1:
        parrafos.insert(0, _APERTURA_PASO[paso][p.confianza].format(quien=quien))
    return _armar(
        asunto,
        saludo,
        parrafos,
        p.llamado,
        numero_whatsapp,
        texto_whatsapp,
        confianza,
        pregunta,
        cabecera_url,
        pie_url,
        enlace_reporte,
        enlace_baja,
    )


def construir_correo_familia(
    miembros: list,
    numero_whatsapp: str,
    texto_whatsapp: str,
    cabecera_url: str | None = None,
    pie_url: str | None = None,
    enlace_reporte: str | None = None,
    paso: int = 1,
    enlace_baja: str | None = None,
) -> Correo:
    """One email for several patients sharing an address (objects with nombre/apellido/eps)."""
    apellidos = {m.apellido for m in miembros}
    comun = apellidos.pop() if len(apellidos) == 1 and "" not in apellidos else ""
    if comun:  # "familia Perez: Ana y Lucia"
        nombres = [m.nombre.removesuffix(comun).strip() or m.nombre for m in miembros]
        saludo = f"Hola, familia {comun}:"
        asunto = (
            f"Familia {comun}: {lista_nombres(nombres)} tienen pendiente su Valoración Integral"
        )
    else:
        nombres = [m.nombre for m in miembros]
        saludo = "Hola:"
        asunto = (
            f"{len(miembros)} integrantes de su familia tienen pendiente su Valoración Integral"
        )
    quien = lista_nombres(nombres)
    asunto = _PREFIJO_FAMILIA[paso] + asunto
    parrafos = [
        f"{quien} tienen pendiente su Valoración Integral de Salud de este año.",
        _CUERPO_FAMILIA,
    ]
    if paso > 1:
        parrafos.insert(0, _APERTURA_PASO[paso]["familia"].format(quien=quien))
    epss = {m.eps for m in miembros}
    aseg = NOMBRE_ASEGURADOR.get(epss.pop()) if len(epss) == 1 else None
    confianza = _CONFIANZA_FAMILIA.format(aseg=aseg) if aseg else ""
    return _armar(
        asunto,
        saludo,
        parrafos,
        _LLAMADO_FAMILIA,
        numero_whatsapp,
        texto_whatsapp,
        confianza,
        f"¿No conoce a {quien}?",
        cabecera_url,
        pie_url,
        enlace_reporte,
        enlace_baja,
    )
