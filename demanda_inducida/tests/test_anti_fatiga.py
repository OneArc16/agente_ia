"""Anti-fatigue rules: family email, 3-step yearly sequence, birthday month, opt-out, weekly cap,
capacity-based volume."""

from datetime import UTC, date, datetime, timedelta

import httpx
import respx
from notificaciones.almacen import Almacen
from notificaciones.tokens import hash_email
from sqlalchemy import text

from app.brevo import BREVO_EVENTS_URL, ClienteBrevo, ResultadoCorreo
from app.config import Settings
from app.job import ejecutar, limite_por_cupos, orden_estable
from app.mensajes import construir_correo, construir_correo_familia
from app.pacientes import Paciente
from app.registro import Registro

SECRETO = "s" * 40
T0 = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)  # 09:00 Bogota, Thursday
ABRIL = datetime(2026, 4, 20, 14, 0, tzinfo=UTC)  # every fixture birthday already passed
NUM = "573112720245"
TXT = "Hola"


class FakeCliente:
    def __init__(self, abiertos=(), eventos_fallan=False):
        self.enviados = []
        self.consultas = []
        self._abiertos = set(abiertos)
        self._fallan = eventos_fallan
        self._n = 0

    def enviar(self, destino, correo):
        self._n += 1
        self.enviados.append((destino, correo))
        return ResultadoCorreo(ok=True, message_id=f"<m{self._n}>")

    def eventos(self, message_id, desde, hasta):
        self.consultas.append(message_id)
        if self._fallan:
            return None
        return {"opened"} if message_id in self._abiertos else {"delivered"}


def _settings(tmp_path=None, **kw) -> Settings:
    data = dict(
        dry_run=False, brevo_email_api_key="k", email_remitente="pym@sism.com.co", factor_cupos=0
    )
    if tmp_path is not None:
        data.update(
            notificaciones_url="http://n",
            notificaciones_secreto=SECRETO,
            notificaciones_db_path=str(tmp_path / "n.sqlite3"),
        )
    data.update(kw)
    return Settings(_env_file=None, **data)


def _correr(engine, cuando=T0, cliente=None, registro=None, limite=100, tmp_path=None, **kw):
    cliente = cliente or FakeCliente()
    ejecutar(
        _settings(tmp_path, **kw),
        engine,
        cliente,
        registro if registro is not None else Registro(":memory:"),
        limite,
        reloj=lambda: cuando,
        pausa=0,
    )
    return cliente


def _sql(engine, *sentencias):
    with engine.begin() as c:
        for s in sentencias:
            c.execute(text(s))


def _alta(engine, id_usuario, nombre, apellido, nacimiento, correo):
    """New ACTIVO PyM patient (contract 1125)."""
    _sql(
        engine,
        f"INSERT INTO usuarios VALUES ({id_usuario},'D{id_usuario}','{nombre}','{apellido}',"
        f"'{nacimiento}','ACTIVO','{correo}',NULL,NULL,NULL)",
        "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) "
        f"VALUES (1125,'CC','D{id_usuario}')",
    )


def _hermana(engine, nacimiento="2019-06-05"):
    """Patient 8 shares fam@gmail.com with patient 1 (Ana Perez)."""
    _alta(engine, 8, "LUCIA", "PEREZ", nacimiento, "fam@gmail.com")


# ---- S2: one email per address -------------------------------------------------------------


def test_patients_sharing_an_email_get_one_family_email(engine):
    _hermana(engine)
    registro = Registro(":memory:")
    enviados = _correr(engine, registro=registro).enviados
    destinos = [d for d, _ in enviados]
    assert destinos.count("fam@gmail.com") == 1 and len(destinos) == len(set(destinos))
    correo = dict(enviados)["fam@gmail.com"]
    assert "familia Perez" in correo.texto and "Ana y Lucia" in correo.texto
    assert registro.historial(2026)[1].pasos == 1 and registro.historial(2026)[8].pasos == 1


def test_family_email_without_common_surname_uses_short_names():
    miembros = [
        Paciente(
            1, "Ana Perez", "primera_infancia", "f@x.co", "COOSALUD", "Perez", date(2023, 3, 1)
        ),
        Paciente(2, "Luis Gomez", "adultez", "f@x.co", "COOSALUD", "Gomez", date(1990, 1, 1)),
    ]
    c = construir_correo_familia(miembros, NUM, TXT)
    assert c.texto.startswith("Hola:") and "Ana Perez y Luis Gomez" in c.texto
    assert "¿No conoce a Ana Perez y Luis Gomez?" not in c.html  # no report link configured


# ---- S3: 3-step yearly sequence -------------------------------------------------------------


def test_sequence_waits_30_days_and_stops_after_three_steps(engine):
    registro = Registro(":memory:")
    abiertos = {f"<m{i}>" for i in range(1, 10)}
    pasos = []
    for dias in (0, 10, 31, 45, 62, 95):
        cliente = FakeCliente(abiertos=abiertos)
        _correr(engine, ABRIL + timedelta(days=dias), cliente, registro)
        pasos.append([c.asunto for _, c in cliente.enviados])
    assert [len(p) for p in pasos] == [len(pasos[0]), 0, len(pasos[0]), 0, len(pasos[0]), 0]
    assert all(a.startswith("Recordatorio") for a in pasos[2])
    assert all(a.startswith("Último aviso") for a in pasos[4])
    assert max(h.pasos for h in registro.historial(2026).values()) == 3


def test_third_step_needs_a_previous_open(engine):
    registro = Registro(":memory:")
    primero = _correr(engine, ABRIL, registro=registro)
    _correr(engine, ABRIL + timedelta(days=31), registro=registro)
    abierto = {"<m1>"}  # only the first email of the first run was opened
    tercero = _correr(engine, ABRIL + timedelta(days=62), FakeCliente(abierto), registro)
    assert [d for d, _ in tercero.enviados] == [primero.enviados[0][0]]


def test_third_step_is_skipped_when_events_cannot_be_read(engine):
    registro = Registro(":memory:")
    _correr(engine, ABRIL, registro=registro)
    _correr(engine, ABRIL + timedelta(days=31), registro=registro)
    tercero = _correr(
        engine, ABRIL + timedelta(days=62), FakeCliente(eventos_fallan=True), registro
    )
    assert tercero.enviados == []


def test_scheduled_appointment_stops_the_sequence(engine):
    _sql(
        engine,
        "INSERT INTO agenda (fecha_cita, idusuario, TipoCita, Estado) VALUES "
        "('2026-12-10','2','890201','Asignada'),('2026-11-01','7','890201','Asignada')",
    )
    destinos = [d for d, _ in _correr(engine).enviados]
    assert "luis@gmail.com" not in destinos  # future appointment
    assert "juan@hotmail.com" in destinos  # past appointment does not count


def test_step_texts_are_different():
    uno, dos, tres = (
        construir_correo("adultez", "Luis Gomez", NUM, TXT, paso=p) for p in (1, 2, 3)
    )
    assert len({uno.asunto, dos.asunto, tres.asunto}) == 3
    assert "Hace unas semanas" in dos.texto and "último recordatorio" in tres.texto
    assert "Hace unas semanas" not in uno.texto


# ---- S4: voluntary opt-out ------------------------------------------------------------------


def test_email_has_opt_out_link_and_opted_out_address_is_skipped(engine, tmp_path):
    enviados = dict(_correr(engine, tmp_path=tmp_path).enviados)
    assert "No deseo recibir más invitaciones" in enviados["luis@gmail.com"].html
    assert "http://n/b/" in enviados["luis@gmail.com"].html
    Almacen(str(tmp_path / "n.sqlite3")).registrar_baja(hash_email("luis@gmail.com"), "di")
    otra = _correr(engine, T0 + timedelta(days=40), tmp_path=tmp_path).enviados
    assert "luis@gmail.com" not in [d for d, _ in otra]


def test_wrong_recipient_report_suppresses_the_whole_address(engine, tmp_path):
    _hermana(engine)
    Almacen(str(tmp_path / "n.sqlite3")).registrar(1, "di", hash_email("fam@gmail.com"))
    destinos = [d for d, _ in _correr(engine, tmp_path=tmp_path).enviados]
    assert "fam@gmail.com" not in destinos and "luis@gmail.com" in destinos


# ---- S5: birthday month ---------------------------------------------------------------------


def test_first_invitation_waits_for_birthday_month_family_rides_along(engine):
    _hermana(engine, nacimiento="2019-06-05")  # June, shares Ana's (March) email
    _alta(engine, 9, "PABLO", "RIOS", "1995-08-08", "p@gmail.com")
    marzo = datetime(2026, 3, 10, 14, 0, tzinfo=UTC)
    enviados = _correr(engine, marzo, limite=1).enviados
    assert [d for d, _ in enviados] == ["fam@gmail.com"]  # birthday month goes first
    assert "Lucia" in enviados[0][1].texto
    todos = [d for d, _ in _correr(engine, marzo).enviados]
    assert "p@gmail.com" not in todos  # August birthday: not yet
    assert "luis@gmail.com" in todos  # January birthday already passed: catch-up


# ---- S6: cross-campaign weekly cap ---------------------------------------------------------


def test_address_contacted_this_week_waits_and_sends_are_logged(engine, tmp_path):
    db = str(tmp_path / "n.sqlite3")
    Almacen(db).registrar_contacto(hash_email("luis@gmail.com"), "vac", T0 - timedelta(days=3))
    destinos = [d for d, _ in _correr(engine, tmp_path=tmp_path).enviados]
    assert "luis@gmail.com" not in destinos and destinos
    assert hash_email(destinos[0]) in Almacen(db).contactados_desde(T0 - timedelta(minutes=1))


def test_dry_run_does_not_log_contacts(engine, tmp_path):
    db = tmp_path / "n.sqlite3"
    cliente = ClienteBrevo(_settings(tmp_path, dry_run=True))
    _correr(engine, cliente=cliente, tmp_path=tmp_path, dry_run=True)
    assert not db.exists() or Almacen(str(db)).contactados_desde(T0 - timedelta(days=1)) == set()


# ---- S7: capacity-based volume -------------------------------------------------------------


def test_daily_limit_from_free_slots():
    assert limite_por_cupos(cupos=415, dias_habiles=10, factor=2.5) == 103
    assert limite_por_cupos(cupos=0, dias_habiles=10, factor=2.5) == 0
    assert limite_por_cupos(cupos=10, dias_habiles=0, factor=2.5) == 0


def test_run_limit_follows_free_general_medicine_slots(engine):
    filas = ",".join(f"('2026-12-{d:02d}',NULL,'890201','Sin asignar')" for d in range(4, 14))
    _sql(
        engine,
        f"INSERT INTO agenda (fecha_cita, idusuario, TipoCita, Estado) VALUES {filas}",
        "INSERT INTO agenda (fecha_cita, idusuario, TipoCita, Estado) VALUES "
        "('2026-12-05',NULL,'890203','Sin asignar'),('2026-12-30',NULL,'890201','Sin asignar')",
    )
    # 10 free 890201 slots in the next 14 days / 9 business days (Dec 8 is a holiday) * 1.0 = 1
    assert len(_correr(engine, factor_cupos=1.0).enviados) == 1
    assert len(_correr(engine, factor_cupos=0).enviados) == 3  # 0 disables the capacity limit


# ---- Brevo events --------------------------------------------------------------------------


@respx.mock
def test_brevo_events_by_message_id():
    ruta = respx.get(BREVO_EVENTS_URL).mock(
        return_value=httpx.Response(
            200, json={"events": [{"event": "delivered"}, {"event": "opened"}]}
        )
    )
    c = ClienteBrevo(_settings())
    assert c.eventos("<a@b>", date(2026, 1, 1), date(2026, 2, 1)) == {"delivered", "opened"}
    q = ruta.calls[0].request.url.params
    assert q["messageId"] == "<a@b>" and q["startDate"] == "2026-01-01"
    assert ruta.calls[0].request.headers["api-key"] == "k"


@respx.mock
def test_brevo_events_error_returns_none():
    respx.get(BREVO_EVENTS_URL).mock(
        return_value=httpx.Response(401, json={"code": "unauthorized"})
    )
    assert ClienteBrevo(_settings()).eventos("<a@b>", date(2026, 1, 1), date(2026, 2, 1)) is None


def test_brevo_events_without_key_returns_none():
    c = ClienteBrevo(_settings(dry_run=True, brevo_email_api_key=None))
    assert c.eventos("<a@b>", date(2026, 1, 1), date(2026, 2, 1)) is None


def test_existing_send_log_is_migrated_as_step_one(tmp_path):
    import sqlite3

    ruta = str(tmp_path / "viejo.sqlite3")
    c = sqlite3.connect(ruta)
    c.execute(
        "CREATE TABLE envios (id INTEGER PRIMARY KEY, id_usuario INTEGER NOT NULL, "
        "curso TEXT NOT NULL, eps TEXT, enviado_en TEXT NOT NULL, ok INTEGER NOT NULL, "
        "message_id TEXT, error TEXT)"
    )
    c.execute(
        "INSERT INTO envios VALUES (1, 5, 'adultez', 'COOSALUD', ?, 1, '<x>', NULL)",
        (T0.isoformat(),),
    )
    c.commit()
    c.close()
    h = Registro(ruta).historial(2026)[5]
    assert (h.pasos, h.ultimo, h.mensajes) == (1, T0, (("<x>", T0),))
    assert sqlite3.connect(ruta).execute("SELECT paso FROM envios").fetchone() == (1,)


# ---- Fair queue order within a priority ----------------------------------------------------


def test_queue_order_mixes_old_and_new_patients_and_is_stable():
    antiguos, nuevos = range(1, 201), range(500_001, 500_201)  # low ids vs recently registered
    orden = sorted([*antiguos, *nuevos], key=lambda i: orden_estable(i, 2026))
    assert 25 <= len(set(orden[:100]) & set(nuevos)) <= 75  # new patients are not left last
    assert orden == sorted([*nuevos, *antiguos], key=lambda i: orden_estable(i, 2026))  # stable
    assert orden != sorted(orden, key=lambda i: orden_estable(i, 2027))  # reshuffled each year


def test_birthday_month_still_goes_before_the_fair_order(engine):
    _alta(engine, 999_999, "NUEVA", "PACIENTE", "1990-04-05", "nueva@gmail.com")  # April, high id
    enviados = _correr(engine, ABRIL, limite=1).enviados
    assert [d for d, _ in enviados] == ["nueva@gmail.com"]
