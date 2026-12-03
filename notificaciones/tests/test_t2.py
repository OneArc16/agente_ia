import base64
import json
import logging
from datetime import UTC, datetime
from io import BytesIO

import httpx
import pytest
import respx
from openpyxl import load_workbook
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from notificaciones.almacen import Almacen
from notificaciones.config import Settings
from notificaciones.reporte import BREVO_EMAIL_URL, enviar_lista
from notificaciones.tokens import hash_email

AHORA = datetime(2026, 12, 4, 13, 0, tzinfo=UTC)  # 08:00 Bogota


@pytest.fixture(autouse=True)
def _sin_destinatarios_reales(monkeypatch, tmp_path):
    monkeypatch.setenv("DESTINATARIOS_ARCHIVO", str(tmp_path / "no-existe.txt"))


@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE usuarios (IdUsuario INT PRIMARY KEY, `Tipo_identificación` TEXT, `Identificación_usuario` TEXT, "
                "Primer_nombre TEXT, Segundo_nombre TEXT, Primer_apellido TEXT, Segundo_apellido TEXT, email TEXT, `CorreoElectrónico` TEXT)"
            )
        )
        c.execute(
            text(
                "INSERT INTO usuarios VALUES (1,'RC','1000000001','ANA',NULL,'PRUEBA','UNO','mama@gmail.com',NULL),"
                "(2,'CC','1000000002','LUIS',NULL,'PRUEBA',NULL,'nuevo@gmail.com','viejo@hotmail.com'),"
                "(3,'CC','1000000003','EVA',NULL,'PRUEBA',NULL,'eva.nueva@gmail.com',NULL)"
            )
        )
    return eng


def _almacen(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    a.registrar(1, "di", hash_email("mama@gmail.com"), datetime(2026, 12, 3, 20, 0, tzinfo=UTC))
    a.registrar(2, "vac", hash_email("viejo@hotmail.com"), datetime(2026, 12, 3, 21, 0, tzinfo=UTC))
    a.registrar(
        3, "di", hash_email("eva.vieja@gmail.com"), datetime(2026, 12, 3, 22, 0, tzinfo=UTC)
    )
    return a


def _settings(tmp_path, destinatarios="siau@sism.com.co\n", **kw):
    ruta = tmp_path / "destinatarios.txt"
    if destinatarios is not None:
        ruta.write_text(destinatarios, encoding="utf-8")
    data = dict(
        dry_run=False,
        brevo_email_api_key="k",
        email_remitente="n@sism.com.co",
        destinatarios_archivo=str(ruta),
        notificaciones_secreto="s" * 40,
    )
    data.update(kw)
    return Settings(_env_file=None, **data)


@respx.mock
def test_sends_excel_list_to_siau_and_marks_reports(engine, tmp_path):
    ruta = respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(201, json={"messageId": "<x>"})
    )
    almacen = _almacen(tmp_path)
    assert enviar_lista(_settings(tmp_path), engine, almacen, AHORA, httpx.Client()) == "sent"
    body = json.loads(ruta.calls.last.request.content)
    assert body["to"] == [{"email": "siau@sism.com.co"}]
    assert body["subject"] == "Correos equivocados reportados por pacientes – 2026-12-04 – 3"
    assert "<b>2</b> siguen con ese correo" in body["htmlContent"]
    filas = list(
        load_workbook(BytesIO(base64.b64decode(body["attachment"][0]["content"]))).active.iter_rows(
            values_only=True
        )
    )
    assert filas[0][:4] == ("Fecha del aviso", "Origen", "Tipo doc.", "Documento")
    assert filas[1] == (
        "2026-12-03 15:00",
        "Demanda inducida",
        "RC",
        "1000000001",
        "ANA PRUEBA UNO",
        "mama@gmail.com",
        "email",
        "Pendiente de corregir",
    )
    assert filas[2][5:] == ("viejo@hotmail.com", "CorreoElectrónico", "Pendiente de corregir")
    assert filas[3][5:] == (None, None, "Ya corregido en DNA Plus")
    assert almacen.pendientes() == []


def test_nothing_sent_without_new_reports(engine, tmp_path):
    assert (
        enviar_lista(_settings(tmp_path), engine, Almacen(str(tmp_path / "v.sqlite3")), AHORA)
        == "empty"
    )


@respx.mock
def test_failed_send_keeps_reports_pending(engine, tmp_path, caplog):
    respx.post(BREVO_EMAIL_URL).mock(
        return_value=httpx.Response(400, json={"code": "invalid_parameter"})
    )
    almacen = _almacen(tmp_path)
    with caplog.at_level(logging.ERROR):
        assert enviar_lista(_settings(tmp_path), engine, almacen, AHORA, httpx.Client()) == "failed"
    assert len(almacen.pendientes()) == 3 and "ALERT" in caplog.text


def test_missing_recipients_fails_and_keeps_reports(engine, tmp_path):
    almacen = _almacen(tmp_path)
    assert enviar_lista(_settings(tmp_path, destinatarios=None), engine, almacen, AHORA) == "failed"
    assert len(almacen.pendientes()) == 3


def test_dry_run_does_not_send_or_mark(engine, tmp_path):
    almacen = _almacen(tmp_path)
    assert enviar_lista(_settings(tmp_path, dry_run=True), engine, almacen, AHORA) == "dry_run"
    assert len(almacen.pendientes()) == 3
