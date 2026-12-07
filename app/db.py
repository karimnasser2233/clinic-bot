"""Engine + session factory. SQLite by default (WAL, one writer at a
time, 30s busy timeout); Postgres via DATABASE_URL with no code change."""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from . import config
from .models import Base

if config.DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        config.DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    # SQLite writers serialize via BEGIN IMMEDIATE: the availability
    # check + insert in booking.py then run as one atomic unit, so two
    # concurrent bookings for the same slot can never both win.
    # (Verified by tests/test_double_booking.py: 10 racers -> 1 winner.)
    # Readers are unaffected (WAL mode). Postgres instead uses
    # SELECT ... FOR UPDATE in booking.py.
    engine.dialect.do_begin = lambda dbapi_conn: dbapi_conn.execute("BEGIN IMMEDIATE")

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:
    engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False,
                            expire_on_commit=False)


def init_db():
    Base.metadata.create_all(bind=engine)
    _migrate()


def _migrate():
    """Lightweight migrations for DBs created by earlier versions.

    create_all() never adds a column to an existing table, so new
    columns are added here, idempotently. (New installs get them
    from create_all above.)
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "conversations" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("conversations")}
    if "channel" not in cols:
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE conversations "
                "ADD COLUMN channel VARCHAR(20) DEFAULT 'whatsapp'"))
