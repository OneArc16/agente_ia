"""SQLite replica of the DNA Plus tables used by the campaign (fake data only)."""

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

HOY = date(2026, 12, 2)

_DDL = [
    "CREATE TABLE usuariosporcontrato (Id INTEGER PRIMARY KEY, idContrato INT, TipoDocumento TEXT, NoDocumento TEXT)",
    """CREATE TABLE usuarios (IdUsuario INT PRIMARY KEY, `Identificación_usuario` TEXT, Primer_nombre TEXT,
        Fecha_nacimient DATE, `Teléfono` TEXT, Estado TEXT)""",
    "CREATE TABLE consultas (No_interno INT PRIMARY KEY, Codigo_Tipo_consulta TEXT, Finalidad_consulta TEXT, `Fecha_atención` DATE)",
    "CREATE TABLE factura (No_interno INT, IdUsuario INT)",
    "CREATE TABLE contratos (idContrato INT PRIMARY KEY, Cod_entidad TEXT)",
]
_DATOS = [
    # id, doc, first name, birth, phone, state
    "INSERT INTO usuarios VALUES (1,'D1','ana maria','2022-05-01','3001111111','ACTIVO')",  # primera infancia
    "INSERT INTO usuarios VALUES (2,'D2','LUIS','1990-01-15','3002222222','ACTIVO')",  # adultez
    "INSERT INTO usuarios VALUES (3,'D3','EVA','1950-03-03','3003333333','ACTIVO')",  # vejez, has VI
    "INSERT INTO usuarios VALUES (4,'D4','RAUL','2000-07-07','6015551234','ACTIVO')",  # landline
    "INSERT INTO usuarios VALUES (5,'D5','SOFIA','2010-02-02','3005555555','INACTIVO')",  # inactive
    "INSERT INTO usuarios VALUES (6,'D6','MARIO','1985-09-09','3006666666','ACTIVO')",  # asistencial only
    "INSERT INTO usuarios VALUES (7,'D7','PEDRO',NULL,'3007777777','ACTIVO')",  # no birthdate
    "INSERT INTO usuarios VALUES (8,'D8','JUAN','2001-01-01','3008888888','ACTIVO')",  # VI last December -> not current this year
    # PyM contracts 1125/1118; D1 appears twice (two contracts) -> counted once
    "INSERT INTO usuariosporcontrato (idContrato, TipoDocumento, NoDocumento) VALUES "
    "(1125,'RC','D1'),(1118,'RC','D1'),(1125,'CC','D2'),(1125,'CC','D3'),(1125,'CC','D4'),"
    "(1125,'TI','D5'),(1115,'CC','D6'),(1125,'CC','D7'),(1118,'CC','D8')",
    # valoración integral: EVA recent; JUAN 2 years ago; LUIS has a 890201 with other purpose
    "INSERT INTO consultas VALUES (100,'890201','11','2026-06-01'),(101,'890201','11','2025-12-15'),"
    "(102,'890201','44','2026-10-01')",
    "INSERT INTO factura VALUES (100,3),(101,8),(102,2)",
    "INSERT INTO contratos VALUES (1125,'EPS042'),(1124,'EPS042'),(1118,'FIDU24'),(1115,'EPS042')",
]


@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as conn:
        for sql in _DDL + _DATOS:
            conn.execute(text(sql))
    return eng


@pytest.fixture(autouse=True)
def _sin_archivo_de_destinatarios(monkeypatch, tmp_path):
    """Tests never read the real destinatarios.txt in the working directory."""
    monkeypatch.setenv("REPORTE_DESTINATARIOS_ARCHIVO", str(tmp_path / "no-existe.txt"))
