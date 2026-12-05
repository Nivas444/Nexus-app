import logging
import time
from typing import Generator
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session
from app.core.config import settings

sql_perf_logger = logging.getLogger("nexus.sql.perf")


def _build_pg_connect_args(*schemas: str) -> dict:
    """
    Passes PostgreSQL `search_path` in the connection startup packet (`options`),
    so it persists across all pooled transactions with ZERO extra SQL round-trips.
    """
    valid_schemas = []
    for s in schemas:
        clean = (s or "").strip()
        if clean and clean not in valid_schemas:
            valid_schemas.append(clean)
    if "public" not in valid_schemas:
        valid_schemas.append("public")
    args = {
        "connect_timeout": 10,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 5,
    }
    if valid_schemas:
        args["options"] = f"-c search_path={','.join(valid_schemas)}"
    return args


def _attach_slow_query_logger(target_engine, threshold_ms: float = 500.0) -> None:
    """Log slow SQL statements (>= threshold_ms) without leaking bind values/PII."""
    @event.listens_for(target_engine, "before_cursor_execute")
    def _before_exec(conn, cursor, statement, parameters, context, executemany):
        conn.info["_nexus_q_start"] = time.perf_counter()

    @event.listens_for(target_engine, "after_cursor_execute")
    def _after_exec(conn, cursor, statement, parameters, context, executemany):
        t0 = conn.info.pop("_nexus_q_start", None)
        if t0 is None:
            return
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if elapsed_ms >= threshold_ms:
            snippet = " ".join((statement or "").split())[:220]
            sql_perf_logger.warning("SLOW_SQL duration_ms=%.1f sql=%s", elapsed_ms, snippet)


_ALL_SCHEMAS = (
    settings.DB_MASTER_SCHEMA,
    settings.DB_PROJECT_SCHEMA,
    settings.DB_ACCOUNTS_SCHEMA,
    settings.DB_ADMIN_SCHEMA,
    settings.DB_INVENTORY_SCHEMA,
    settings.DB_INFRA_INVENTORY_SCHEMA,
    settings.DB_PURCHASE_SCHEMA,
)

_master_uri = settings.sqlalchemy_database_uri
_project_uri = settings.sqlalchemy_project_database_uri
_accounts_uri = settings.sqlalchemy_accounts_database_uri

# Primary unified connection pool (reused across all schemas when pointing to the same Supabase DB)
engine = create_engine(
    _master_uri,
    pool_pre_ping=False,
    pool_size=8,
    max_overflow=12,
    pool_timeout=30,
    pool_recycle=240,
    connect_args=_build_pg_connect_args(*_ALL_SCHEMAS),
)
_attach_slow_query_logger(engine)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides a database session per request
    and ensures proper closing on completion.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Share the primary engine & connection pool when Project DB uses the same Supabase PostgreSQL instance
# (eliminates redundant TCP+TLS+Supavisor cold-connect handshakes and reduces connection exhaustion)
if str(_project_uri) == str(_master_uri):
    project_engine = engine
    ProjectSessionLocal = SessionLocal
else:
    project_engine = create_engine(
        _project_uri,
        pool_pre_ping=False,
        pool_size=6,
        max_overflow=8,
        pool_timeout=30,
        pool_recycle=240,
        connect_args=_build_pg_connect_args(
            settings.DB_PROJECT_SCHEMA,
            settings.DB_MASTER_SCHEMA,
        ),
    )
    _attach_slow_query_logger(project_engine)
    ProjectSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=project_engine)


def get_project_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency providing a database session to Nexus_Project DB.
    """
    db = ProjectSessionLocal()
    try:
        yield db
    finally:
        db.close()


# Share the primary engine & connection pool when Accounts DB uses the same Supabase PostgreSQL instance
if str(_accounts_uri) == str(_master_uri):
    accounts_engine = engine
    AccountsSessionLocal = SessionLocal
else:
    accounts_engine = create_engine(
        _accounts_uri,
        pool_pre_ping=False,
        pool_size=6,
        max_overflow=8,
        pool_timeout=30,
        pool_recycle=240,
        connect_args=_build_pg_connect_args(
            settings.DB_ACCOUNTS_SCHEMA,
            settings.DB_MASTER_SCHEMA,
        ),
    )
    _attach_slow_query_logger(accounts_engine)
    AccountsSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=accounts_engine)


def get_accounts_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency providing a database session to Nexus_Accounts DB.
    """
    db = AccountsSessionLocal()
    try:
        yield db
    finally:
        db.close()
