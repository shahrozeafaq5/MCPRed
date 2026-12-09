import sqlite3

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DATABASE_URL = "sqlite:///./mcpred.db"

def enable_foreign_keys(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def _configure_sqlite_connection(dbapi_connection, connection_record):
    # SQLAlchemy emits BEGIN explicitly for reads, writes, and outer savepoints.
    if hasattr(dbapi_connection, "autocommit"):
        dbapi_connection.autocommit = sqlite3.LEGACY_TRANSACTION_CONTROL
    dbapi_connection.isolation_level = None
    enable_foreign_keys(dbapi_connection, connection_record)


def _begin_sqlite_transaction(connection):
    mode = connection.get_execution_options().get("sqlite_begin_mode", "DEFERRED")
    if mode == "IMMEDIATE":
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    elif mode == "DEFERRED":
        connection.exec_driver_sql("BEGIN")
    else:
        raise ValueError(f"Unsupported SQLite begin mode: {mode}")


def configure_sqlite_engine(engine):
    """Enable foreign keys and explicit transactions before the first connection."""
    if engine.dialect.name != "sqlite":
        raise ValueError("SQLite transaction configuration requires a SQLite engine")
    if not event.contains(engine, "begin", _begin_sqlite_transaction):
        event.listen(engine, "connect", _configure_sqlite_connection)
        event.listen(engine, "begin", _begin_sqlite_transaction)
        engine.update_execution_options(mcpred_sqlite_transactions=True)
    return engine


def require_configured_sqlite(bind):
    """Reject unsafe binds before acquiring a connection or emitting a savepoint."""
    if bind.dialect.name != "sqlite" or not bind.engine.get_execution_options().get("mcpred_sqlite_transactions"):
        raise ValueError("Discovery requires a SQLite engine configured by configure_sqlite_engine")


engine = configure_sqlite_engine(create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
))


class Base(DeclarativeBase):
    pass


# Database session factory
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


# Database session dependency
def get_db():
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
