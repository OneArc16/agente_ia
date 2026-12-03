import pytest
from fastapi.testclient import TestClient

from notificaciones.almacen import Almacen
from notificaciones.cliente import Notificaciones
from notificaciones.config import Settings
from notificaciones.tokens import firmar, hash_email, verificar
from notificaciones.web import ConfigError, create_app

SECRETO = "s" * 40
OTRO = "o" * 40


# ---- tokens --------------------------------------------------------------------------


def test_token_roundtrip_has_no_personal_data():
    token = firmar(1234, "Mama@Gmail.com", "di", SECRETO)
    p = verificar(token, SECRETO)
    assert (p.id_usuario, p.origen, p.email_hash) == (1234, "di", hash_email("mama@gmail.com"))
    assert "mama" not in token.lower() and "gmail" not in token.lower()


@pytest.mark.parametrize(
    "alterar",
    [
        lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),  # signature changed
        lambda t: (
            firmar(9999, "x@y.co", "di", SECRETO).split(".")[0] + "." + t.split(".")[1]
        ),  # payload swapped
        lambda t: "basura",
        lambda t: "a.b.c",
    ],
)
def test_tampered_or_garbage_tokens_are_rejected(alterar):
    assert verificar(alterar(firmar(1, "a@b.co", "vac", SECRETO)), SECRETO) is None


def test_token_from_another_secret_is_rejected():
    assert verificar(firmar(1, "a@b.co", "di", OTRO), SECRETO) is None


def test_token_rules():
    with pytest.raises(ValueError):
        firmar(1, "a@b.co", "xx", SECRETO)
    with pytest.raises(ValueError):
        firmar(1, "a@b.co", "di", "corto")


# ---- store and sender helpers --------------------------------------------------------------


def test_reports_are_idempotent_and_suppress_only_that_email(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    assert a.registrar(7, "di", hash_email("a@b.co")) is True
    assert a.registrar(7, "vac", hash_email("A@B.co")) is False  # same patient + email
    assert a.suprimido(7, hash_email("a@b.co"))
    assert not a.suprimido(7, hash_email("nuevo@b.co"))  # corrected email in DNA Plus
    assert not a.suprimido(8, hash_email("a@b.co"))
    assert [r.id_usuario for r in a.pendientes()] == [7]


def test_pending_reports_are_marked_notified(tmp_path):
    a = Almacen(str(tmp_path / "n.sqlite3"))
    a.registrar(1, "di", hash_email("a@b.co"))
    a.registrar(2, "vac", hash_email("c@d.co"))
    a.marcar_notificados([r.id for r in a.pendientes()][:1])
    assert [r.id_usuario for r in a.pendientes()] == [2]


def test_sender_helper_builds_link_and_checks_suppression(tmp_path):
    db = str(tmp_path / "n.sqlite3")
    n = Notificaciones("http://localhost:8090/", SECRETO, db)
    url = n.enlace(5, "a@b.co", "vac")
    assert (
        url.startswith("http://localhost:8090/r/")
        and verificar(url.rsplit("/", 1)[1], SECRETO).id_usuario == 5
    )
    assert n.suprimido(5, "a@b.co") is False  # store file does not exist yet
    Almacen(db).registrar(5, "vac", hash_email("a@b.co"))
    assert Notificaciones("http://x", SECRETO, db).suprimido(5, "A@b.co ")


def test_sender_helper_disabled_without_config():
    n = Notificaciones(None, None, None)
    assert not n.activo and n.enlace(1, "a@b.co", "di") is None and not n.suprimido(1, "a@b.co")


# ---- web -----------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path):
    almacen = Almacen(str(tmp_path / "n.sqlite3"))
    app = create_app(Settings(_env_file=None, notificaciones_secreto=SECRETO), almacen)
    return TestClient(app), almacen


def test_get_only_shows_confirmation_and_registers_nothing(web):
    cliente, almacen = web
    token = firmar(10, "a@b.co", "di", SECRETO)
    r = cliente.get(f"/r/{token}")
    assert r.status_code == 200 and "Confirmar: este correo no es para mí" in r.text
    assert f'action="/r/{token}"' in r.text and 'method="post"' in r.text
    assert almacen.pendientes() == []


def test_post_registers_report_once(web):
    cliente, almacen = web
    token = firmar(10, "a@b.co", "di", SECRETO)
    assert "No volverá a recibir estos correos" in cliente.post(f"/r/{token}").text
    assert cliente.post(f"/r/{token}").status_code == 200  # repeated click: same page
    assert [(r.id_usuario, r.origen) for r in almacen.pendientes()] == [(10, "di")]


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_invalid_token_is_rejected_without_registering(web, metodo):
    cliente, almacen = web
    r = getattr(cliente, metodo)("/r/" + firmar(10, "a@b.co", "di", OTRO))
    assert r.status_code == 400 and "Enlace no válido" in r.text
    assert almacen.pendientes() == []


def test_pages_have_no_personal_data_and_no_api_docs(web):
    cliente, _ = web
    r = cliente.get("/r/" + firmar(10, "mama@gmail.com", "di", SECRETO))
    assert "gmail" not in r.text and "noindex" in r.text
    assert cliente.get("/docs").status_code == 404 and cliente.get("/health").json() == {
        "status": "ok"
    }


def test_app_requires_a_strong_secret():
    with pytest.raises(ConfigError):
        create_app(Settings(_env_file=None, notificaciones_secreto="corto"))


def test_pages_use_logo_and_brand_colors(web):
    cliente, _ = web
    r = cliente.get("/r/" + firmar(10, "a@b.co", "di", SECRETO))
    assert 'src="/static/sism-logo.png"' in r.text
    for color in ("#2BB6D7", "#238CA5", "#2DD3CD", "#295273"):  # sism.com.co palette
        assert color in r.text
    logo = cliente.get("/static/sism-logo.png")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png"
    assert logo.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_root_is_a_friendly_page_not_404(web):
    cliente, almacen = web
    r = cliente.get("/")
    assert r.status_code == 200 and "Avísenos aquí" in r.text
    assert almacen.pendientes() == []


def test_confirmation_text_mentions_family_nucleus(web):
    cliente, _ = web
    r = cliente.get("/r/" + firmar(10, "a@b.co", "di", SECRETO))
    assert "no está dirigido a usted ni a una persona de su núcleo familiar" in r.text


@pytest.mark.parametrize("ruta", ["/", "/r/invalido"])
def test_contact_email_on_landing_and_invalid_pages(web, ruta):
    cliente, _ = web
    assert 'href="mailto:citasmedicas@sism.com.co"' in cliente.get(ruta).text


def test_confirmation_page_offers_siau_email(web):
    cliente, _ = web
    r = cliente.get("/r/" + firmar(10, "a@b.co", "di", SECRETO))
    assert "O puede escribirnos al correo de Atención al Usuario" in r.text
    assert r.text.index("Confirmar: este correo no es para mí") < r.text.index(
        "citasmedicas@sism.com.co"
    )


@pytest.mark.parametrize("ruta", ["/", "/r/invalido", "/r/" + firmar(10, "a@b.co", "di", SECRETO)])
def test_pages_offer_advisors_whatsapp(web, ruta):
    cliente, _ = web
    r = cliente.get(ruta)
    assert "o al WhatsApp de nuestros asesores" in r.text
    assert r.text.count('href="https://wa.me/573205184998"') == 2  # contact block + footer
    assert "320 518 4998" in r.text
