"""PostgreSQL persistence, retention, and incident state transitions."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from netpulse.config import get_settings
from netpulse.models import Alert, CheckResult


SCHEMA_LOCK = 815030
WRITE_LOCK = 815031
CHECK_LIMIT = 24_000
ALERT_LIMIT = 1_000


def connect():
    return psycopg.connect(
        get_settings().database_url,
        connect_timeout=5,
        options="-c statement_timeout=5000",
        row_factory=dict_row,
    )


def init_schema() -> None:
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        db.execute(schema, prepare=False)


def ready() -> None:
    with connect() as db:
        db.execute("SELECT 1 FROM checks LIMIT 1")


def has_history() -> bool:
    settings = get_settings()
    with connect() as db:
        row = db.execute(
            "SELECT EXISTS(SELECT 1 FROM checks WHERE simulated = %s AND service_id = ANY(%s)) AS present",
            (settings.demo_mode, [target.id for target in settings.targets]),
        ).fetchone()
    return row["present"]


def save_cycle(results: list[CheckResult], slow_ms: float) -> None:
    if not results:
        return
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        for result in results:
            inserted = db.execute(
                """
                INSERT INTO checks (service_id, kind, checked_at, ok, latency_ms, status_code, detail, simulated)
                VALUES (%(service_id)s, %(kind)s, %(checked_at)s, %(ok)s, %(latency_ms)s,
                        %(status_code)s, %(detail)s, %(simulated)s)
                ON CONFLICT DO NOTHING
                RETURNING 1
                """,
                result.model_dump(),
            ).fetchone()
            if inserted and result.kind == "http":
                evaluate_alerts(db, result, slow_ms)


def evaluate_alerts(db, result: CheckResult, slow_ms: float) -> None:
    latest = db.execute(
        """
        SELECT checked_at, ok FROM checks WHERE service_id = %s AND simulated = %s AND kind = 'http'
        ORDER BY checked_at DESC LIMIT 3
        """,
        (result.service_id, result.simulated),
    ).fetchall()
    if latest[0]["checked_at"] != result.checked_at:
        return

    if result.ok:
        change_alert(db, result, "http_down", "critical", None)
    elif len(latest) == 3 and all(not row["ok"] for row in latest):
        change_alert(db, result, "http_down", "critical", "HTTP failed on three or more consecutive checks")

    slow = result.ok and result.latency_ms is not None and result.latency_ms > slow_ms
    change_alert(
        db, result, "slow_http", "warning",
        f"HTTP latency exceeded {slow_ms:g} ms" if slow else None,
    )


def change_alert(db, result: CheckResult, rule: str, severity: str, message: str | None) -> None:
    if message is None:
        db.execute(
            """
            UPDATE alerts SET resolved_at = %s, updated_at = %s
            WHERE service_id = %s AND rule = %s AND simulated = %s AND resolved_at IS NULL
            """,
            (result.checked_at, result.checked_at, result.service_id, rule, result.simulated),
        )
        return
    db.execute(
        """
        INSERT INTO alerts (service_id, rule, severity, opened_at, updated_at, message, simulated)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (service_id, rule, simulated) WHERE resolved_at IS NULL
        DO UPDATE SET updated_at = EXCLUDED.updated_at, message = EXCLUDED.message
        """,
        (result.service_id, rule, severity, result.checked_at, result.checked_at, message, result.simulated),
    )


def list_checks(hours: int, service_ids: list[str], simulated: bool) -> tuple[list[CheckResult], bool]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    with connect() as db:
        rows = db.execute(
            """
            SELECT service_id, kind, checked_at, ok, latency_ms, status_code, detail, simulated
            FROM checks WHERE simulated = %s AND checked_at >= %s AND service_id = ANY(%s)
            ORDER BY checked_at DESC, service_id, kind LIMIT %s
            """,
            (simulated, cutoff, service_ids, CHECK_LIMIT + 1),
        ).fetchall()
    return [CheckResult.model_validate(row) for row in rows[:CHECK_LIMIT]], len(rows) > CHECK_LIMIT


def list_alerts(hours: int, service_ids: list[str], simulated: bool) -> tuple[list[Alert], bool]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    with connect() as db:
        rows = db.execute(
            """
            SELECT id, service_id, rule, severity, opened_at, updated_at, resolved_at, message
            FROM alerts WHERE simulated = %s AND (resolved_at IS NULL OR resolved_at >= %s)
                AND service_id = ANY(%s)
            ORDER BY (resolved_at IS NULL) DESC, updated_at DESC, id DESC LIMIT %s
            """,
            (simulated, cutoff, service_ids, ALERT_LIMIT + 1),
        ).fetchall()
    return [Alert.model_validate(row) for row in rows[:ALERT_LIMIT]], len(rows) > ALERT_LIMIT


def prune_history(retention_days: int) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    with connect() as db:
        db.execute("DELETE FROM checks WHERE checked_at < %s", (cutoff,))
        db.execute("DELETE FROM alerts WHERE resolved_at < %s", (cutoff,))
