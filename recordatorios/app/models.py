"""ORM models."""

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class TipoRecordatorio(StrEnum):
    H24 = "24h"
    H2 = "2h"


class Canal(StrEnum):
    WHATSAPP = "whatsapp"
    SMS = "sms"


class EstadoRecordatorio(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"
    SKIPPED = "skipped"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _str_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    # Stored as VARCHAR + CHECK constraint (portable, easy to migrate) using the enum values.
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=16,
        values_callable=lambda e: [m.value for m in e],
    )


class RecordatorioEnviado(Base):
    __tablename__ = "recordatorios_enviados"
    __table_args__ = (
        UniqueConstraint("cita_id", "tipo", "canal", name="uq_recordatorio_cita_tipo_canal"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cita_id: Mapped[str] = mapped_column(String(128))
    tipo: Mapped[TipoRecordatorio] = mapped_column(_str_enum(TipoRecordatorio, "tipo_recordatorio"))
    canal: Mapped[Canal] = mapped_column(_str_enum(Canal, "canal"))
    estado: Mapped[EstadoRecordatorio] = mapped_column(
        _str_enum(EstadoRecordatorio, "estado_recordatorio"),
        default=EstadoRecordatorio.PENDING,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(255), index=True)
    error_codigo: Mapped[str | None] = mapped_column(String(64))
    error_detalle: Mapped[str | None] = mapped_column(String(500))
    telefono_hash: Mapped[str] = mapped_column(String(128))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class CursorVentana(Base):
    """End (exclusive) of the last processed window per reminder type.

    The next run starts its window here, so delayed or skipped runs leave no gaps.
    """

    __tablename__ = "cursores_ventana"

    tipo: Mapped[TipoRecordatorio] = mapped_column(
        _str_enum(TipoRecordatorio, "tipo_cursor"), primary_key=True
    )
    hasta_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
