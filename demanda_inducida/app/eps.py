"""Display names of the PyM contract EPS (contratos.Cod_entidad)."""

EPS_PYM = {"EPS042": "COOSALUD", "FIDU24": "FOMAG"}  # column order in reports


def nombre_eps(codigo: str | None) -> str:
    return EPS_PYM.get((codigo or "").strip(), (codigo or "SIN EPS").strip() or "SIN EPS")


# How the insurer is named to the patient (trust line in induced-demand emails).
NOMBRE_ASEGURADOR = {
    "COOSALUD": "Coosalud EPS",
    "FOMAG": "FOMAG (Fondo Nacional de Prestaciones Sociales del Magisterio)",
}
