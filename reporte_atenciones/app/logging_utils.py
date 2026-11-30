"""Logging setup with masking of sensitive data.

Code logs counts only, never patient data. As defense in depth this filter
also masks long digit runs (documents, phones) and redacts known secrets in
every record, including tracebacks.
"""

import logging
import re
from collections.abc import Iterable

_DIGITOS_RE = re.compile(r"\d{7,}")
REDACTADO = "***REDACTED***"


def _enmascarar_digitos(match: re.Match) -> str:
    valor = match.group(0)
    return "*" * (len(valor) - 4) + valor[-4:]


def enmascarar_texto(texto: str, secretos: Iterable[str] = ()) -> str:
    for secreto in secretos:
        if secreto:
            texto = texto.replace(secreto, REDACTADO)
    return _DIGITOS_RE.sub(_enmascarar_digitos, texto)


class FiltroDatosSensibles(logging.Filter):
    def __init__(self, secretos: Iterable[str] = ()) -> None:
        super().__init__()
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
    for ruidoso in ("httpx", "httpcore", "apscheduler.executors.default"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
