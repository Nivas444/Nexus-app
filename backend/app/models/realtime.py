"""
SQLAlchemy ORM Model for Nexus ERP Distributed Real-Time Event Log.

Stored in `nexus_admin.realtime_events` so multiple FastAPI instances (Render / AWS)
share a durable, ordered, RBAC-scoped event stream without relying on single-process
in-memory globals or exposing Supabase credentials to the browser.
"""

from sqlalchemy import BigInteger, Column, DateTime, Index, String, Text, func

from app.db.base import Base


class RealtimeEvent(Base):
    __tablename__ = "realtime_events"
    __table_args__ = (
        Index("ix_realtime_events_created_at", "created_at"),
        Index("ix_realtime_events_module_id", "module", "id"),
        {"schema": "nexus_admin"},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    event_type = Column(String(20), nullable=False)  # INSERT | UPDATE | DELETE
    module = Column(String(64), nullable=False)      # purchase | inventory | accounts | commercial | projects | master | admin
    resource = Column(String(128), nullable=False)   # e.g. /purchase/pr
    entity_id = Column(String(128), nullable=True)
    endpoint = Column(String(255), nullable=False)
    actor_user_id = Column(BigInteger, nullable=True)
    required_permissions = Column(Text, nullable=True)  # comma-separated RBAC permission codes
    payload = Column(Text, nullable=True)               # sanitized compact JSON
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
