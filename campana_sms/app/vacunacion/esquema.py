"""PAI Colombia schedule for children under 5, as reminder milestones.

Source: docs/Esquema_Vacunacion_Menores_5_Anos_PAI_Colombia.xlsx. Each milestone uses the standard
target age of its range (e.g. "1.5 a 2 Meses" -> 2 months). Excluded on purpose: newborn doses
(applied at birth) and the measles-rubella "dosis cero" (depends on a temporary circular).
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


_PENTA = "Difteria, tos ferina, tétanos, Haemophilus influenzae tipo b y hepatitis B"
_POLIO = "Poliomielitis"
_ROTA = "Diarrea aguda grave por rotavirus"
_NEUMO = "Neumonía, otitis, meningitis y bacteriemia por neumococo"
_INFLU = "Infección respiratoria grave por influenza"
_SRP = "Sarampión, rubéola y paperas"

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
)
