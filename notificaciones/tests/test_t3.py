"""Anti-fatigue support: address-level suppression, voluntary opt-out, shared contact log."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from notificaciones.almacen import Almacen
from notificaciones.cliente import Notificaciones
from notificaciones.config import Settings
from notificaciones.tokens import firmar, hash_email, verificar
from notificaciones.web import create_app

SECRETO = "s" * 40
T0 = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)


# ---- store ---------------------------------------------------------------------------------


def test_address_report_suppresses_every_patient_of_that_email(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    a.registrar(7, "di", hash_email("familia@b.co"))
    assert a.correo_reportado(hash_email("FAMILIA@b.co"))
    assert not a.correo_reportado(hash_email("otra@b.co"))


def test_opt_out_is_idempotent_and_per_address(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    assert a.registrar_baja(hash_email("a@b.co"), "di", T0) is True
    assert a.registrar_baja(hash_email("a@b.co"), "di", T0) is False
    assert a.dado_de_baja(hash_email("a@b.co"), "di")
    assert not a.dado_de_baja(hash_email("a@b.co"), "vac")  # vaccination is not affected
    assert not a.dado_de_baja(hash_email("c@d.co"), "di")
    assert a.bajas_desde("di", T0 - timedelta(days=1)) == 1
    assert a.bajas_desde("di", T0 + timedelta(days=1)) == 0


def test_contact_log_returns_addresses_contacted_since(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    a.registrar_contacto(hash_email("a@b.co"), "vac", T0)
    a.registrar_contacto(hash_email("c@d.co"), "di", T0 - timedelta(days=8))
    assert a.contactados_desde(T0 - timedelta(days=7)) == {hash_email("a@b.co")}


# ---- sender helper -------------------------------------------------------------------------


def test_helper_builds_opt_out_link_and_reads_store(tmp_path):
    db = str(tmp_path / "n.sqlite3")
    n = Notificaciones("http://x/", SECRETO, db)
    url = n.enlace_baja(5, "a@b.co", "di")
    assert url.startswith("http://x/b/") and verificar(url.rsplit("/", 1)[1], SECRETO)
    # nothing stored yet: no file is needed to answer
    assert not n.dado_de_baja("a@b.co", "di") and not n.correo_reportado("a@b.co")
    assert n.contactados_desde(T0) == set()
    n.registrar_contacto("A@b.co ", "vac", T0)  # creates the store
    assert n.contactados_desde(T0 - timedelta(days=1)) == {hash_email("a@b.co")}
    Almacen(db).registrar_baja(hash_email("a@b.co"), "di", T0)
    Almacen(db).registrar(5, "di", hash_email("a@b.co"))
    m = Notificaciones("http://x", SECRETO, db)
    assert m.dado_de_baja("a@b.co", "di") and m.correo_reportado("a@b.co")


def test_helper_without_config_is_inert():
    n = Notificaciones(None, None, None)
    assert n.enlace_baja(1, "a@b.co", "di") is None
    n.registrar_contacto("a@b.co", "di", T0)  # no store configured: ignored
    assert n.contactados_desde(T0) == set() and not n.dado_de_baja("a@b.co", "di")


# ---- web -----------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path):
    almacen = Almacen(str(tmp_path / "n.sqlite3"))
    app = create_app(Settings(_env_file=None, notificaciones_secreto=SECRETO), almacen)
    return TestClient(app), almacen


def test_opt_out_get_only_confirms(web):
    cliente, almacen = web
    r = cliente.get(f"/b/{firmar(9, 'a@b.co', 'di', SECRETO)}")
    assert r.status_code == 200
    assert "No deseo recibir más invitaciones" in r.text and 'method="post"' in r.text
    assert not almacen.dado_de_baja(hash_email("a@b.co"), "di")


def test_opt_out_post_registers_once(web):
    cliente, almacen = web
    token = firmar(9, "a@b.co", "di", SECRETO)
    for _ in range(2):
        r = cliente.post(f"/b/{token}")
        assert r.status_code == 200 and "No volverá a recibir" in r.text
    assert almacen.dado_de_baja(hash_email("a@b.co"), "di")
    assert almacen.bajas_desde("di", T0 - timedelta(days=3650)) == 1
    assert almacen.pendientes() == []  # an opt-out is not a wrong-recipient report


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_opt_out_rejects_invalid_token(web, metodo):
    cliente, almacen = web
    r = getattr(cliente, metodo)("/b/abc.def")
    assert r.status_code == 400 and "Enlace no válido" in r.text


def test_counts_for_the_weekly_report(tmp_path):
    db = str(tmp_path / "n.sqlite3")
    a = Almacen(db)
    a.registrar(1, "di", hash_email("a@b.co"), T0)
    a.registrar(2, "vac", hash_email("c@d.co"), T0)
    a.registrar(3, "di", hash_email("e@f.co"), T0 - timedelta(days=10))
    a.registrar_baja(hash_email("a@b.co"), "di", T0)
    assert a.reportes_desde("di", T0 - timedelta(days=7)) == 1
    n = Notificaciones(None, None, db)
    assert n.reportes_desde("di", T0 - timedelta(days=7)) == 1
    assert n.bajas_desde("di", T0 - timedelta(days=7)) == 1
    assert Notificaciones(None, None, None).bajas_desde("di", T0) == 0
