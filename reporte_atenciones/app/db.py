"""Read-only access to the source MySQL database.

The provided database user has write privileges, so the code itself enforces
read-only mode: every new connection runs ``SET SESSION TRANSACTION READ ONLY``
and MySQL rejects any write attempted through it.
"""

from sqlalchemy import Engine, create_engine, event


def normalizar_url(url: str) -> str:
    """Use the pure-Python PyMySQL driver when the URL has no explicit driver."""
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url.removeprefix("mysql://")
    return url


def _forzar_solo_lectura(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SET SESSION TRANSACTION READ ONLY")
    finally:
        cursor.close()


def make_engine_solo_lectura(url: str) -> Engine:
    url = normalizar_url(url)
    connect_args = {}
    if url.startswith("mysql"):
        connect_args = {"connect_timeout": 15, "read_timeout": 120, "charset": "utf8mb4"}
    engine = create_engine(url, pool_pre_ping=True, pool_recycle=3600, connect_args=connect_args)
    if engine.dialect.name == "mysql":
        event.listen(engine, "connect", _forzar_solo_lectura)
    return engine
