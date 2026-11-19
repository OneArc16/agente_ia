import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError

from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.models import Canal, EstadoRecordatorio, RecordatorioEnviado, TipoRecordatorio


@pytest.fixture
def clean_env(monkeypatch):
    for var in ("DRY_RUN", "META_ACCESS_TOKEN", "BREVO_API_KEY", "BREVO_SMS_SENDER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")


def test_dry_run_is_true_by_default(clean_env):
    assert Settings(_env_file=None).dry_run is True


def test_secrets_are_not_exposed_in_repr(clean_env, monkeypatch):
    monkeypatch.setenv("META_ACCESS_TOKEN", "super-secret-meta-token")
    monkeypatch.setenv("BREVO_API_KEY", "super-secret-brevo-key")
    settings = Settings(_env_file=None)
    rendered = repr(settings) + str(settings) + settings.model_dump_json()
    assert "super-secret-meta-token" not in rendered
    assert "super-secret-brevo-key" not in rendered
    assert settings.meta_access_token.get_secret_value() == "super-secret-meta-token"


def test_sms_sender_longer_than_11_chars_is_rejected(clean_env, monkeypatch):
    monkeypatch.setenv("BREVO_SMS_SENDER", "ClinicaMagdalena")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def _row(**overrides):
    data = dict(
        cita_id="cita-1",
        tipo=TipoRecordatorio.H24,
        canal=Canal.WHATSAPP,
        telefono_hash="abc",
    )
    data.update(overrides)
    return RecordatorioEnviado(**data)


def test_new_row_defaults_to_pending_with_utc_timestamps(session):
    session.add(_row())
    session.commit()
    row = session.scalars(select(RecordatorioEnviado)).one()
    assert row.estado is EstadoRecordatorio.PENDING
    assert row.creado_en is not None and row.actualizado_en is not None


def test_unique_constraint_on_cita_tipo_canal(session):
    session.add(_row())
    session.commit()
    session.add(_row())
    with pytest.raises(IntegrityError):
        session.commit()


def test_same_cita_allows_other_tipo_or_canal(session):
    session.add_all(
        [
            _row(),
            _row(tipo=TipoRecordatorio.H2),
            _row(canal=Canal.SMS),
        ]
    )
    session.commit()
    assert len(session.scalars(select(RecordatorioEnviado)).all()) == 3


def test_enum_values_are_stored_as_spec_strings(session):
    session.add(_row(tipo=TipoRecordatorio.H2, canal=Canal.SMS))
    session.commit()
    stored = (
        session.connection()
        .exec_driver_sql("SELECT tipo, canal, estado FROM recordatorios_enviados")
        .one()
    )
    assert tuple(stored) == ("2h", "sms", "pending")


def test_invalid_estado_is_rejected(session):
    session.add(_row(estado="enviado"))
    with pytest.raises((StatementError, LookupError)):
        session.commit()
