"""App database (separate from SAP): SQL Server database BSC_PRODUCTION in production, SQLite in demo/tests."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.orm.decl_base import _declarative_constructor

from .config import settings


class Base(DeclarativeBase):
    def __init__(self, **kw):
        # Apply column defaults at construction, so new objects are usable before the first flush.
        for col in self.__table__.columns:
            key = self.__mapper__.get_property_by_column(col).key
            if key in kw or col.default is None or col.primary_key:
                continue
            if col.default.is_scalar:
                kw[key] = col.default.arg
            elif col.default.is_callable:
                try:
                    kw[key] = col.default.arg(None)  # SQLAlchemy wraps callables to take a context argument
                except Exception:
                    pass
        _declarative_constructor(self, **kw)


def make_engine(url: str):
    if url.startswith("sqlite"):
        Path(url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(url, connect_args={"check_same_thread": False}, future=True)
    if url.startswith("postgresql"):
        # Neon: small pool, checked before use (Neon closes idle connections), short connect timeout
        return create_engine(url, pool_size=3, max_overflow=2, pool_pre_ping=True, pool_recycle=300,
                             connect_args={"connect_timeout": 10}, future=True)
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800, future=True)


engine = make_engine(settings.appdb_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# Bump when tables or columns change: a matching stamp lets a cold start skip the table checks.
SCHEMA_VER = "PRD-02.1"


def _schema_stamp(eng):
    from sqlalchemy import text
    try:
        with eng.connect() as c:
            return c.execute(text("SELECT value FROM app_kv WHERE " + '"key"' + " = 'schema'")).scalar()
    except Exception:
        return None


def init_db(eng=None):
    from . import models  # noqa: F401
    eng = eng or engine
    if _schema_stamp(eng) != SCHEMA_VER:
        Base.metadata.create_all(eng)
        _add_missing_columns(eng)
        with Session(eng) as db:
            row = db.get(models.KeyValue, "schema")
            if row is None:
                db.add(models.KeyValue(key="schema", value=SCHEMA_VER))
            else:
                row.value = SCHEMA_VER
            db.commit()
    install_tag()  # created once at start-up, never inside a posting transaction


def _add_missing_columns(eng):
    """Upgrade an existing app database in place: add columns that a newer version introduced.
    New columns are added as NULL-able, so existing rows stay valid; nothing is ever dropped."""
    from sqlalchemy import inspect, text
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ctype = col.type.compile(dialect=eng.dialect)
                q = eng.dialect.identifier_preparer
                conn.execute(text(f"ALTER TABLE {q.quote(table.name)} ADD {q.quote(col.name)} {ctype} NULL"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def next_no(db: Session, prefix: str) -> str:
    """Document numbers like WO-2627-00001 (financial year 26-27). Locked row so two users never get the same."""
    from .models import Counter
    now = datetime.now()
    fy = now.year % 100 if now.month >= 4 else (now.year - 1) % 100
    key = f"{prefix}-{fy:02d}{fy + 1:02d}"
    row = db.execute(select(Counter).where(Counter.name == key).with_for_update()
                     .with_hint(Counter, "WITH (UPDLOCK, ROWLOCK)", "mssql")).scalar_one_or_none()
    if row is None:
        row = Counter(name=key, value=0)
        db.add(row)
        db.flush()
    row.value += 1
    db.flush()
    return f"{key}-{row.value:05d}"


_install_tag = None


def install_tag() -> str:
    """Short random tag per app database, put in every SAP marker, so a reset app database can never
    mistake an old SAP document for one of its own when checking before a retry."""
    global _install_tag
    if _install_tag is None:
        import secrets
        from .models import Counter
        with SessionLocal() as db:
            row = db.get(Counter, "INSTALL")
            if row is None:
                row = Counter(name="INSTALL", value=secrets.randbelow(9000) + 1000)
                db.add(row)
                db.commit()
            _install_tag = str(row.value)
    return _install_tag
