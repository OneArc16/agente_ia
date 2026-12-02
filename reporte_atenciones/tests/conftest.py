"""SQLite replica of the DNA Plus tables/columns used by the report (fake data only)."""

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

DIA = date(2026, 11, 30)

_DDL = [
    """CREATE TABLE agenda (idagenda INTEGER PRIMARY KEY, fecha_cita DATE, idhora VARCHAR(5),
        idmedico VARCHAR(12), idusuario VARCHAR(18), IdSede INT, Entidad VARCHAR(50),
        TipoCita VARCHAR(50), Estado VARCHAR(50))""",
    """CREATE TABLE usuarios (IdUsuario INT PRIMARY KEY, `Identificación_usuario` VARCHAR(20),
        `Tipo_identificación` VARCHAR(2), Primer_nombre VARCHAR(20), Segundo_nombre VARCHAR(20),
        Primer_apellido VARCHAR(30), Segundo_apellido VARCHAR(30), Codigo_eps VARCHAR(30))""",
    "CREATE TABLE empleados (`Código_empleado` VARCHAR(12) PRIMARY KEY, Nombre_empleado VARCHAR(40))",
    "CREATE TABLE sedes (IdSede INT PRIMARY KEY, Sede VARCHAR(50))",
    "CREATE TABLE contratos (idContrato INT PRIMARY KEY, Cod_entidad VARCHAR(30))",
    "CREATE TABLE tventidades (Codigo VARCHAR(6) PRIMARY KEY, NombreEntidad VARCHAR(255))",
    "CREATE TABLE tipoconsultas (CUPS VARCHAR(10), Tipo_Consulta VARCHAR(100))",
]

_DATOS = [
    "INSERT INTO usuarios VALUES (1,'1000000001','CC','ANA',NULL,'PRUEBA','UNO','EPS01'),"
    "(2,'1000000002','TI','LUIS','  MARIO ','PRUEBA',NULL,'EPS02'),(3,'1000000003','CC','EVA',NULL,'PRUEBA',NULL,'EPS01')",
    "INSERT INTO empleados VALUES ('M1','DRA. GOMEZ'),('M2','DR. PEREZ')",
    "INSERT INTO sedes VALUES (10,'SEDE CENTRO'),(20,'SEDE NORTE')",
    "INSERT INTO contratos VALUES (5001,'EPS01'),(5002,'EPS02')",
    "INSERT INTO tventidades VALUES ('EPS01','NUEVA EPS'),('EPS02','SANITAS')",
    # 890201 is duplicated on purpose (production has duplicated CUPS rows)
    "INSERT INTO tipoconsultas VALUES ('890201','CONSULTA MEDICINA GENERAL'),('890201','CONSULTA MEDICINA GENERAL'),('890203','CONSULTA ODONTOLOGICA')",
    # attended today (3), one with unknown doctor/contract
    "INSERT INTO agenda VALUES (1,'2026-11-30','08:00','M1','1',10,'5001','890201','Atendido')",
    "INSERT INTO agenda VALUES (2,'2026-11-30','07:20','M2','2',20,'5002','890203','Atendido')",
    "INSERT INTO agenda VALUES (3,'2026-11-30','09:40','MX','3',10,'9999','999999','Atendido')",
    # same day, other states
    "INSERT INTO agenda VALUES (4,'2026-11-30','10:00','M1','1',10,'5001','890201','Cumplida')",
    "INSERT INTO agenda VALUES (5,'2026-11-30','10:20','M1','2',10,'5001','890201','Cumplida')",
    "INSERT INTO agenda VALUES (6,'2026-11-30','11:00','M1','3',10,NULL,'890201','Asignada')",
    # free slot: no patient, no entity
    "INSERT INTO agenda VALUES (8,'2026-11-30','11:20','M2',NULL,20,NULL,'890201','Sin asignar')",
    # attended another day
    "INSERT INTO agenda VALUES (7,'2026-11-29','08:00','M1','1',10,'5001','890201','Atendido')",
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
