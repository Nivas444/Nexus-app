import logging
import re
import time
from typing import Generator, Tuple
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session
from app.core.config import settings

sql_perf_logger = logging.getLogger("nexus.sql.perf")
_SQL_STRING_LITERAL_RE = re.compile(r"'(?:''|[^'])*'")


def _classify_sql(statement: str) -> Tuple[str, str]:
    """Classify SQL statement into (category, operation) for structured logging without PII."""
    s = (statement or "").strip()
    upper = s.upper()
    lower = s.lower()

    if upper.startswith("SELECT"):
        operation = "SELECT"
    elif upper.startswith("INSERT"):
        operation = "INSERT"
    elif upper.startswith("UPDATE"):
        operation = "UPDATE"
    elif upper.startswith("DELETE"):
        operation = "DELETE"
    elif upper.startswith(("CREATE", "ALTER", "DROP")):
        operation = "DDL"
    else:
        operation = "SQL"

    if "realtime_events" in lower or "pg_notify" in lower or "listen " in lower:
        category = "realtime_poll" if operation == "SELECT" and "pg_notify" not in lower else "realtime_publish"
    elif "pg_catalog" in lower or "information_schema" in lower:
        category = "schema_metadata"
    elif "auth_" in lower:
        category = "auth"
    elif "nexus_purchase" in lower or "purchase_request" in lower:
        category = "purchase"
    elif "nexus_accounts" in lower or "account_bank" in lower or "receipt_indus" in lower:
        category = "accounts"
    elif "nexus_project" in lower or "telecom_project" in lower or "project_expenses" in lower:
        category = "projects"
    elif "nexus_master" in lower or "vendor_master" in lower or "company_" in lower:
        category = "master"
    else:
        category = "business_query"

    return category, operation


def _sanitize_sql_snippet(statement: str, max_len: int = 200) -> str:
    """Collapse whitespace and redact any inline string literals so PII/secrets are never logged."""
    collapsed = " ".join((statement or "").split())
    redacted = _SQL_STRING_LITERAL_RE.sub("'?'", collapsed)
    return redacted[:max_len]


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


def _attach_slow_query_logger(
    target_engine,
    threshold_ms: float = 500.0,
    realtime_threshold_ms: float = 2500.0,
) -> None:
    """
    Log slow SQL statements with category & operation without leaking bind values/PII.
    - Business queries warn at >= 500 ms.
    - Routine realtime polling queries log at DEBUG normally and warn only if genuinely degraded (>= 2500 ms).
    - SQL errors are ALWAYS logged at ERROR level (without bind parameter values).
    """
    @event.listens_for(target_engine, "before_cursor_execute")
    def _before_exec(conn, cursor, statement, parameters, context, executemany):
        conn.info["_nexus_q_start"] = time.perf_counter()

    @event.listens_for(target_engine, "after_cursor_execute")
    def _after_exec(conn, cursor, statement, parameters, context, executemany):
        t0 = conn.info.pop("_nexus_q_start", None)
        if t0 is None:
            return
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        category, operation = _classify_sql(statement)

        if category == "realtime_poll":
            if elapsed_ms >= realtime_threshold_ms:
                sql_perf_logger.warning(
                    "SLOW_SQL category=%s operation=%s duration_ms=%.1f sql=%s",
                    category,
                    operation,
                    elapsed_ms,
                    _sanitize_sql_snippet(statement),
                )
            else:
                sql_perf_logger.debug(
                    "SQL_TIMING category=%s operation=%s duration_ms=%.1f",
                    category,
                    operation,
                    elapsed_ms,
                )
            return

        if elapsed_ms >= threshold_ms:
            sql_perf_logger.warning(
                "SLOW_SQL category=%s operation=%s duration_ms=%.1f sql=%s",
                category,
                operation,
                elapsed_ms,
                _sanitize_sql_snippet(statement),
            )

    @event.listens_for(target_engine, "handle_error")
    def _on_sql_error(exception_context):
        stmt = getattr(exception_context, "statement", "") or ""
        exc = getattr(exception_context, "original_exception", None) or getattr(exception_context, "sqlalchemy_exception", None)
        category, operation = _classify_sql(stmt)
        sql_perf_logger.error(
            "SQL_ERROR category=%s operation=%s error=%s sql=%s",
            category,
            operation,
            exc.__class__.__name__ if exc else "UnknownError",
            _sanitize_sql_snippet(stmt),
        )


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
