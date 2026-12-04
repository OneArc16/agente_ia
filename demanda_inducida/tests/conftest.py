"""SQLite replica of the DNA Plus tables used (fake data only)."""

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

HOY = date(2026, 12, 3)

_SQL = [
    "CREATE TABLE usuariosporcontrato (Id INTEGER PRIMARY KEY, idContrato INT, TipoDocumento TEXT, NoDocumento TEXT)",
    "CREATE TABLE contratos (idContrato INT PRIMARY KEY, Cod_entidad TEXT)",
    "CREATE TABLE usuarios (IdUsuario INT PRIMARY KEY, `Identificación_usuario` TEXT, Primer_nombre TEXT, Primer_apellido TEXT, Fecha_nacimient DATE, Estado TEXT, email TEXT, `CorreoElectrónico` TEXT)",
    "CREATE TABLE consultas (No_interno INT PRIMARY KEY, Codigo_Tipo_consulta TEXT, Finalidad_consulta TEXT, `Fecha_atención` DATE)",
    "CREATE TABLE factura (No_interno INT, IdUsuario INT)",
    "CREATE TABLE agenda (idagenda INTEGER PRIMARY KEY, fecha_cita DATE, idusuario TEXT, TipoCita TEXT, Estado TEXT)",
    "INSERT INTO contratos VALUES (1125,'EPS042'),(1124,'EPS042'),(1118,'FIDU24'),(1115,'EPS042')",
    # id, doc, name, birth, state, email, correo
    "INSERT INTO usuarios VALUES (1,'D1','ana','perez','2023-03-01','ACTIVO','Fam@Gmail.com',NULL)",  # primera infancia
    "INSERT INTO usuarios VALUES (2,'D2','LUIS','GOMEZ','1990-01-15','ACTIVO','luis@gmail.com',NULL)",  # adultez
    "INSERT INTO usuarios VALUES (3,'D3','EVA','DIAZ','1950-03-03','ACTIVO','eva@gmail.com',NULL)",  # vejez, VI this year
    "INSERT INTO usuarios VALUES (4,'D4','RAUL','RUIZ','2000-07-07','ACTIVO','',NULL)",  # no email
    "INSERT INTO usuarios VALUES (5,'D5','SOFIA','LOPEZ','2010-02-02','INACTIVO','s@gmail.com',NULL)",  # inactive
    "INSERT INTO usuarios VALUES (6,'D6','MARIO','MORA','1985-09-09','ACTIVO','m@gmail.com',NULL)",  # asistencial only
    "INSERT INTO usuarios VALUES (7,'D7','JUAN','DE LA HOZ','2001-01-01','ACTIVO',NULL,'juan@hotmail.com')",  # VI last year; fallback email
    "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES "
    "(1125,'RC','D1'),(1125,'CC','D2'),(1125,'CC','D3'),(1125,'CC','D4'),(1125,'TI','D5'),(1115,'CC','D6'),(1118,'CC','D7')",
    "INSERT INTO consultas VALUES (100,'890201','11','2026-06-01'),(101,'890201','11','2025-12-15'),(102,'890201','44','2026-10-01')",
    "INSERT INTO factura VALUES (100,3),(101,7),(102,2)",
    # phones added after the positional inserts above (Teléfono, Celular)
    "ALTER TABLE usuarios ADD COLUMN `Teléfono` TEXT",
    "ALTER TABLE usuarios ADD COLUMN Celular TEXT",
    "UPDATE usuarios SET `Teléfono` = '3004444444' WHERE IdUsuario = 4",  # no email, mobile
    "UPDATE usuarios SET `Teléfono` = '6015551234', Celular = '3002222222' WHERE IdUsuario = 2",
]


@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as conn:
        for sql in _SQL:
            conn.execute(text(sql))
    return eng


@pytest.fixture(autouse=True)
def _sin_destinatarios_reales(monkeypatch, tmp_path):
    """Tests never read the real destinatarios.txt in the working directory."""
    monkeypatch.setenv("REPORTE_DESTINATARIOS_ARCHIVO", str(tmp_path / "no-existe.txt"))
