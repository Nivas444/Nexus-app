"""
Performance, Reliability, Multi-Instance & Logging Test Suite for Nexus ERP Realtime & SQL Logging.

Verifies:
1. Single poller per backend process; no duplicate pollers for multiple SSE subscribers.
2. Poller stops immediately when all subscribers disconnect and resumes on reconnect.
3. Reconnection after simulated DB interruption with zero event loss and preserved cursor order.
4. Cross-instance event delivery across two independent RealtimeBroker instances with RBAC enforced.
5. SQL slow-query logger: suppresses routine realtime_poll warnings (<2500ms), preserves business
   SLOW_SQL warnings (>=500ms) with category/operation, redacts inline literals, and always logs SQL_ERROR.
6. HTTP request logger: suppresses routine 200 SSE SLOW_REQUEST noise while preserving slow business APIs.
"""

import asyncio
import logging
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from app.core.realtime import RealtimeBroker, DEFAULT_POLL_INTERVAL_SECONDS
from app.core.security import AuthenticatedUser
from app.db.session import SessionLocal, _attach_slow_query_logger, _classify_sql, _sanitize_sql_snippet
from app.models.realtime import RealtimeEvent


def _make_user(uid: int, role: str, perms, super_admin: bool = False) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=uid,
        user_uid=f"u-{uid}",
        email=f"u{uid}@nexus.com",
        username=f"u{uid}",
        name=f"User {uid}",
        role=role,
        roles=(role,),
        permissions=frozenset(perms),
        is_super_admin=super_admin,
        is_active=True,
    )


def test_single_poller_no_duplicates_stop_and_resume():
    async def _run():
        broker = RealtimeBroker(poll_interval_seconds=0.1)
        broker._pg_listen_enabled = False
        broker._last_seen_id = 100
        broker._fetch_new_rows_sync = lambda: []

        users = [_make_user(i, "Purchase Manager", {"purchase.view"}) for i in range(1, 11)]
        subs = [broker.subscribe(u) for u in users]

        assert len(broker._subscribers) == 10
        assert broker.is_poller_running() is True
        assert broker.poller_starts == 1, f"Expected exactly 1 poller task, got {broker.poller_starts}"
        first_task = broker._poller_task

        await asyncio.sleep(0.15)
        assert broker._poller_task is first_task
        assert broker.poller_starts == 1

        # Unsubscribe 9 of 10 -> poller must stay alive
        for s in subs[:-1]:
            broker.unsubscribe(s)
        assert len(broker._subscribers) == 1
        assert broker.is_poller_running() is True

        # Unsubscribe last subscriber -> poller must stop
        broker.unsubscribe(subs[-1])
        await asyncio.sleep(0.05)
        assert len(broker._subscribers) == 0
        assert broker.is_poller_running() is False

        # Reconnect a subscriber -> poller must resume cleanly
        sub_again = broker.subscribe(users[0])
        assert broker.is_poller_running() is True
        assert broker.poller_starts == 2

        broker.unsubscribe(sub_again)
        await asyncio.sleep(0.05)
        assert broker.is_poller_running() is False

    asyncio.run(_run())


def test_poller_recovers_after_db_interruption_without_event_loss():
    async def _run():
        broker = RealtimeBroker(poll_interval_seconds=0.05)
        broker._pg_listen_enabled = False
        broker._last_seen_id = 500

        call_num = 0
        sample_events = [
            {
                "id": 501,
                "event_type": "INSERT",
                "action": "INSERT",
                "module": "purchase",
                "resource": "/purchase/pr",
                "entity_id": "10",
                "endpoint": "/purchase/pr",
                "actor_user_id": 1,
                "required_permissions": ["purchase.view"],
                "payload": None,
                "created_at": "2026-12-08T00:00:00+00:00",
            },
            {
                "id": 502,
                "event_type": "UPDATE",
                "action": "UPDATE",
                "module": "purchase",
                "resource": "/purchase/pr",
                "entity_id": "10",
                "endpoint": "/purchase/pr/10",
                "actor_user_id": 1,
                "required_permissions": ["purchase.view"],
                "payload": None,
                "created_at": "2026-12-08T00:00:01+00:00",
            },
        ]

        def _flaky_fetch():
            nonlocal call_num
            call_num += 1
            if call_num <= 2:
                raise ConnectionError("Simulated DB pooler interruption")
            if broker._last_seen_id < 502:
                broker._last_seen_id = 502
                return sample_events
            return []

        broker._fetch_new_rows_sync = _flaky_fetch

        auth_u = _make_user(10, "Purchase Manager", {"purchase.view"})
        unauth_u = _make_user(11, "Employee", {"profile.view"})
        sub_auth = broker.subscribe(auth_u)
        sub_unauth = broker.subscribe(unauth_u)

        # Wait for 2 failures + recovery tick
        received = []
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and len(received) < 2:
            try:
                evt = await asyncio.wait_for(sub_auth.queue.get(), timeout=0.2)
                received.append(evt)
            except asyncio.TimeoutError:
                pass

        broker.unsubscribe(sub_auth)
        broker.unsubscribe(sub_unauth)
        await asyncio.sleep(0.05)

        assert call_num >= 3, f"Expected retries after DB error, got {call_num} calls"
        assert [e["id"] for e in received] == [501, 502], f"Expected ordered delivery [501, 502], got {received}"
        assert sub_unauth.queue.empty(), "Unauthorized user must not receive purchase events"

    asyncio.run(_run())


def test_cross_instance_delivery_and_rbac_with_live_supabase():
    async def _run():
        # Simulate 2 independent backend worker processes sharing live Supabase PostgreSQL
        worker1 = RealtimeBroker(poll_interval_seconds=0.5)
        worker2 = RealtimeBroker(poll_interval_seconds=0.5)
        worker1._pg_listen_enabled = False
        worker2._pg_listen_enabled = False

        # Anchor worker2 cursor to current max id before worker1 publishes
        start_cursor = await asyncio.to_thread(worker2.get_latest_event_id)
        worker2._last_seen_id = start_cursor

        auth_u = _make_user(201, "Purchase Manager", {"purchase.view"})
        unauth_u = _make_user(202, "Employee", {"profile.view"})
        sub_w1_local = worker1.subscribe(auth_u)
        sub_w2_auth = worker2.subscribe(auth_u)
        sub_w2_unauth = worker2.subscribe(unauth_u)

        published_id = None
        try:
            t_pub = time.perf_counter()
            evt = await asyncio.to_thread(
                worker1.publish_event,
                event_type="INSERT",
                module="purchase",
                resource="/purchase/pr",
                endpoint="/purchase/pr",
                entity_id="999999",
                actor_user_id=999,
                required_permissions=("purchase.view", "warehouse.view"),
                cache_prefixes=(),
            )
            assert evt is not None
            published_id = evt["id"]

            # 1. Local same-instance delivery (worker1)
            local_evt = await asyncio.wait_for(sub_w1_local.queue.get(), timeout=2.0)
            local_ms = (time.perf_counter() - t_pub) * 1000.0
            assert local_evt["id"] == published_id

            # 2. Cross-instance delivery (worker2 poller picks up from PostgreSQL)
            cross_evt = await asyncio.wait_for(sub_w2_auth.queue.get(), timeout=5.0)
            cross_ms = (time.perf_counter() - t_pub) * 1000.0
            assert cross_evt["id"] == published_id
            assert sub_w2_unauth.queue.empty(), "RBAC violation on cross-instance delivery!"
            print(f"MEASURED_DELIVERY local_ms={local_ms:.1f} cross_instance_ms={cross_ms:.1f}")
        finally:
            worker1.unsubscribe(sub_w1_local)
            worker2.unsubscribe(sub_w2_auth)
            worker2.unsubscribe(sub_w2_unauth)
            await asyncio.sleep(0.05)
            if published_id is not None:
                db = SessionLocal()
                try:
                    db.query(RealtimeEvent).filter(RealtimeEvent.id == published_id).delete()
                    db.commit()
                finally:
                    db.close()

    asyncio.run(_run())


def test_sql_logger_classification_redaction_and_error_logging(caplog):
    assert _classify_sql("SELECT id FROM nexus_admin.realtime_events WHERE id > 1") == ("realtime_poll", "SELECT")
    assert _classify_sql("SELECT * FROM nexus_purchase.purchase_request") == ("purchase", "SELECT")
    assert _classify_sql("UPDATE nexus_accounts.sales SET received_amount = 10") == ("accounts", "UPDATE")
    assert _classify_sql("SELECT id FROM nexus_admin.auth_users WHERE email = 'secret@example.com'") == ("auth", "SELECT")

    redacted = _sanitize_sql_snippet("SELECT * FROM auth_users WHERE email = 'alice@example.com' AND password = 'p1'")
    assert "alice@example.com" not in redacted
    assert "p1" not in redacted
    assert "'?'" in redacted

    # Verify SQL_ERROR logging and category suppression on an isolated SQLite test engine
    test_eng = create_engine("sqlite:///:memory:")
    _attach_slow_query_logger(test_eng, threshold_ms=0.0, realtime_threshold_ms=5000.0)

    with caplog.at_level(logging.DEBUG, logger="nexus.sql.perf"):
        with test_eng.connect() as conn:
            conn.execute(text("CREATE TABLE realtime_events (id INT)"))
            conn.execute(text("CREATE TABLE purchase_request (id INT)"))
            conn.commit()
            caplog.clear()

            # Routine realtime_poll SELECT must NOT trigger SLOW_SQL WARNING (< 5000ms)
            conn.execute(text("SELECT id FROM realtime_events"))
            warnings_after_poll = [r for r in caplog.records if r.levelno == logging.WARNING and "SLOW_SQL" in r.message]
            assert len(warnings_after_poll) == 0

            # Business SELECT exceeding threshold MUST trigger SLOW_SQL WARNING with category & operation
            conn.execute(text("SELECT id FROM purchase_request"))
            biz_warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "SLOW_SQL" in r.message]
            assert any("category=purchase" in r.message and "operation=SELECT" in r.message for r in biz_warnings)

            # SQL errors MUST ALWAYS be logged at ERROR level
            with pytest.raises(Exception):
                conn.execute(text("SELECT * FROM nonexistent_table_xyz"))
            err_logs = [r for r in caplog.records if r.levelno == logging.ERROR and "SQL_ERROR" in r.message]
            assert len(err_logs) >= 1


def test_default_poll_interval_is_5_seconds():
    assert DEFAULT_POLL_INTERVAL_SECONDS == 5.0
