"""PAI Colombia schedule for children, as reminder milestones.

Sources: docs/Esquema_Vacunacion_Menores_5_Anos_PAI_Colombia.xlsx (under 5) and the MinSalud
staggered introduction of the dengue vaccine (2026, prioritized municipalities including Santa
Marta): two doses three months apart from 9 years; 10-year-olds included by IPS SISM decision.
Each milestone uses the standard target age of its range (e.g. "1.5 a 2 Meses" -> 2 months).
Excluded on purpose: newborn doses (applied at birth) and the measles-rubella "dosis cero"
(depends on a temporary circular).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Vacuna:
    nombre: str
    dosis: str
    protege_de: str


@dataclass(frozen=True)
class Hito:
    clave: str  # stable id used in the send log
    meses: int  # age in months at which the vaccines are due
    edad: str  # human label, e.g. "2 meses"
    vacunas: tuple[Vacuna, ...]
    nota: str = ""  # extra paragraph for the family; {quien} = child's name


_PENTA = "Difteria, tos ferina, tétanos, Haemophilus influenzae tipo b y hepatitis B"
_POLIO = "Poliomielitis"
_ROTA = "Diarrea aguda grave por rotavirus"
_NEUMO = "Neumonía, otitis, meningitis y bacteriemia por neumococo"
_INFLU = "Infección respiratoria grave por influenza"
_SRP = "Sarampión, rubéola y paperas"
_DENGUE = "Dengue causado por los cuatro serotipos del virus (DENV-1, DENV-2, DENV-3 y DENV-4)"
_NOTA_DENGUE = (
    "Si {quien} tuvo dengue recientemente, debe esperar tres meses antes de recibir la vacuna. "
    "El esquema tiene dos dosis con tres meses de diferencia. La vacuna no reemplaza la "
    "prevención: use repelente y elimine los criaderos de mosquitos en casa."
)

ESQUEMA: tuple[Hito, ...] = (
    Hito(
        "2m",
        2,
        "2 meses",
        (
            Vacuna("Pentavalente", "Primera dosis", _PENTA),
            Vacuna("Antipolio inactivada (VIP)", "Primera dosis", _POLIO),
            Vacuna("Rotavirus", "Primera dosis", _ROTA),
            Vacuna("Neumococo", "Primera dosis", _NEUMO),
        ),
    ),
    Hito(
        "4m",
        4,
        "4 meses",
        (
            Vacuna("Pentavalente", "Segunda dosis", _PENTA),
            Vacuna("Antipolio inactivada (VIP)", "Segunda dosis", _POLIO),
            Vacuna("Rotavirus", "Segunda dosis", _ROTA),
            Vacuna("Neumococo", "Segunda dosis", _NEUMO),
        ),
    ),
    Hito(
        "6m",
        6,
        "6 meses",
        (
            Vacuna("Pentavalente", "Tercera dosis", _PENTA),
            Vacuna("Antipolio inactivada (VIP)", "Tercera dosis", _POLIO),
            Vacuna("Influenza estacional", "Primera dosis", _INFLU),
        ),
    ),
    Hito("7m", 7, "7 meses", (Vacuna("Influenza estacional", "Segunda dosis", _INFLU),)),
    Hito("9m", 9, "9 meses", (Vacuna("Fiebre amarilla", "Dosis única", "Fiebre amarilla"),)),
    Hito(
        "12m",
        12,
        "1 año",
        (
            Vacuna("Triple viral (SRP)", "Primera dosis", _SRP),
            Vacuna("Varicela", "Primera dosis", "Varicela"),
            Vacuna("Neumococo", "Refuerzo", _NEUMO),
            Vacuna("Hepatitis A", "Dosis única", "Hepatitis A"),
        ),
    ),
    Hito(
        "18m",
        18,
        "1 año y medio (18 meses)",
        (
            Vacuna("Pentavalente", "Primer refuerzo", _PENTA),
            Vacuna("Antipolio inactivada (VIP)", "Primer refuerzo", _POLIO),
            Vacuna("Triple viral (SRP)", "Segunda dosis", _SRP),
        ),
    ),
    Hito("2a", 24, "2 años", (Vacuna("Influenza estacional", "Dosis anual", _INFLU),)),
    Hito("3a", 36, "3 años", (Vacuna("Influenza estacional", "Dosis anual", _INFLU),)),
    Hito("4a", 48, "4 años", (Vacuna("Influenza estacional", "Dosis anual", _INFLU),)),
    Hito(
        "5a",
        60,
        "5 años",
        (
            Vacuna("DPT", "Segundo refuerzo", "Difteria, tos ferina y tétanos"),
            Vacuna("Antipolio inactivada (VIP)", "Segundo refuerzo", _POLIO),
            Vacuna("Varicela", "Refuerzo", "Varicela"),
        ),
    ),
    Hito(
        "9a",
        108,
        "9 años",
        (Vacuna("Dengue (tetravalente)", "Primera dosis", _DENGUE),),
        _NOTA_DENGUE,
    ),
    Hito(
        "9a3m",
        111,
        "9 años y 3 meses",
        (Vacuna("Dengue (tetravalente)", "Segunda dosis", _DENGUE),),
        _NOTA_DENGUE,
    ),
    Hito(
        "10a",
        120,
        "10 años",
        (Vacuna("Dengue (tetravalente)", "Dos dosis, si aún no completa el esquema", _DENGUE),),
        _NOTA_DENGUE,
    ),
)

# Oldest milestone, in years (rounded up): children older than this are not selected.
EDAD_MAXIMA_ANIOS = -(-max(h.meses for h in ESQUEMA) // 12)
