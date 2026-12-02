import logging
import sys

import pytest
from pydantic import ValidationError
from sqlalchemy import event

from app.config import Settings
from app.db import _forzar_solo_lectura, make_engine_solo_lectura, normalizar_url
from app.logging_utils import REDACTADO, FiltroDatosSensibles, enmascarar_texto


def _settings(**overrides) -> Settings:
    data = dict(atenciones_database_url="sqlite://")
    data.update(overrides)
    return Settings(_env_file=None, **data)


def test_defaults_are_safe():
    s = _settings()
    assert s.dry_run is True
    assert s.hora_minuto == (8, 0) and s.reporte_dias == "mon-fri"
    assert s.timezone == "America/Bogota"
    assert s.destinatarios == []


def test_database_url_is_secret():
    s = _settings(atenciones_database_url="mysql://u:topsecretpw@10.0.0.1:3306/db")
    assert "topsecretpw" not in repr(s) + str(s) + s.model_dump_json()


def test_recipients_are_parsed_normalized_and_deduplicated():
    s = _settings(reporte_destinatarios=" A@Clinica.com ; b@clinica.com, a@clinica.com ,")
    assert s.destinatarios == ["a@clinica.com", "b@clinica.com"]


@pytest.mark.parametrize("valor", ["no-es-correo", "a@clinica.com, @x.com", "a@b"])
def test_invalid_recipients_are_rejected(valor):
    with pytest.raises(ValidationError):
        _settings(reporte_destinatarios=valor)


@pytest.mark.parametrize("valor", ["5:30", "17:60", "24:00", "1730"])
def test_invalid_send_time_is_rejected(valor):
    with pytest.raises(ValidationError):
        _settings(reporte_hora=valor)


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        ("mysql://u:p@h:3306/db", "mysql+pymysql://u:p@h:3306/db"),
        ("mysql+pymysql://u:p@h/db", "mysql+pymysql://u:p@h/db"),
        ("sqlite://", "sqlite://"),
    ],
)
def test_url_without_driver_uses_pymysql(url, esperado):
    assert normalizar_url(url) == esperado


def test_mysql_engine_forces_read_only_on_every_connection():
    engine = make_engine_solo_lectura("mysql://u:p@127.0.0.1:1/db")
    assert engine.dialect.driver == "pymysql"
    assert event.contains(engine, "connect", _forzar_solo_lectura)


def test_read_only_listener_runs_set_session_read_only():
    ejecutados = []

    class Cursor:
        def execute(self, sql):
            ejecutados.append(sql)

        def close(self):
            pass

    class Conexion:
        def cursor(self):
            return Cursor()

    _forzar_solo_lectura(Conexion(), None)
    assert ejecutados == ["SET SESSION TRANSACTION READ ONLY"]


def test_logging_masks_long_digit_runs_and_secrets():
    assert enmascarar_texto("doc 1082345678 y tel 3001234567") == "doc ******5678 y tel ******4567"
    assert enmascarar_texto("token abcdef123", ["abcdef123"]) == f"token {REDACTADO}"
    assert enmascarar_texto("fecha 2026-11-30 total 145") == "fecha 2026-11-30 total 145"


def test_logging_filter_masks_tracebacks():
    filtro = FiltroDatosSensibles(["client-secret-value"])
    try:
        raise ValueError("doc 1082345678 client-secret-value")
    except ValueError:
        registro = logging.LogRecord(
            "t", logging.ERROR, __file__, 1, "x %s", ("1082345678",), sys.exc_info()
        )
    filtro.filter(registro)
    salida = logging.Formatter().format(registro)
    assert "1082345678" not in salida and "client-secret-value" not in salida


def _archivo(tmp_path, contenido: str):
    ruta = tmp_path / "destinatarios.txt"
    ruta.write_text(contenido, encoding="utf-8")
    return str(ruta)


def test_recipients_file_takes_precedence_over_env(tmp_path):
    ruta = _archivo(
        tmp_path,
        "# Gerencia\nGerente@SISM.com.co\n\n# Coordinación\ncoord@sism.com.co  # jefe\n"
        "gerente@sism.com.co\n",
    )
    s = _settings(reporte_destinatarios="otro@sism.com.co", reporte_destinatarios_archivo=ruta)
    assert s.destinatarios == ["gerente@sism.com.co", "coord@sism.com.co"]


def test_recipients_file_is_reread_on_every_access(tmp_path):
    ruta = _archivo(tmp_path, "a@sism.com.co\n")
    s = _settings(reporte_destinatarios_archivo=ruta)
    assert s.destinatarios == ["a@sism.com.co"]
    _archivo(tmp_path, "a@sism.com.co\nb@sism.com.co\n")
    assert s.destinatarios == ["a@sism.com.co", "b@sism.com.co"]


def test_invalid_line_in_recipients_file_raises_with_line_number(tmp_path):
    from app.config import DestinatariosError

    ruta = _archivo(tmp_path, "a@sism.com.co\nesto-no-es-correo\n")
    with pytest.raises(DestinatariosError, match="line 2"):
        _ = _settings(reporte_destinatarios_archivo=ruta).destinatarios


def test_env_recipients_used_when_file_is_missing(tmp_path):
    s = _settings(
        reporte_destinatarios="a@sism.com.co",
        reporte_destinatarios_archivo=str(tmp_path / "no.txt"),
    )
    assert s.destinatarios == ["a@sism.com.co"]
