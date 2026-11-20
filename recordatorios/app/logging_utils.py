"""Logging setup with masking of sensitive data.

Defense in depth: code should already log masked phones only, but this filter
also masks phone-like digit runs and redacts known secret values in every
record, including exception tracebacks.
"""

import logging
import re
from collections.abc import Iterable

from app.telefonos import enmascarar

# +57 3XX XXX XXXX in its common spellings, plus any other run of 10+ digits.
_TELEFONO_RE = re.compile(r"(?:\+?57[\s-]?)?3\d{2}[\s-]?\d{3}[\s-]?\d{4}\b|\+?\d{10,}")
REDACTADO = "***REDACTED***"


def enmascarar_texto(texto: str, secretos: Iterable[str] = ()) -> str:
    for secreto in secretos:
        if secreto:
            texto = texto.replace(secreto, REDACTADO)
    return _TELEFONO_RE.sub(lambda m: enmascarar(m.group(0)), texto)


class FiltroDatosSensibles(logging.Filter):
    def __init__(self, secretos: Iterable[str] = ()) -> None:
        super().__init__()
        # Ignore very short values: replacing them would mangle unrelated text.
        self._secretos = tuple(s for s in secretos if s and len(s) >= 6)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = enmascarar_texto(record.getMessage(), self._secretos)
        record.args = None
        if record.exc_info:
            texto = logging.Formatter().formatException(record.exc_info)
            record.exc_text = enmascarar_texto(texto, self._secretos)
            record.exc_info = None
        return True


def configurar_logging(nivel: str = "INFO", secretos: Iterable[str] = ()) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(FiltroDatosSensibles(secretos))
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel)
    # httpx logs every request URL at INFO; keep it quiet.
    for ruidoso in ("httpx", "httpcore", "apscheduler.executors.default"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
