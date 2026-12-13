from datetime import datetime, timezone
from uuid import uuid4
import os

from fastapi.testclient import TestClient
import pytest

from netpulse import store
from netpulse.api import app
from netpulse.config import get_settings, parse_target
from netpulse.models import CheckResult


@pytest.fixture
def demo_client(monkeypatch):
    monkeypatch.setenv("NETPULSE_DATABASE_URL", "postgresql://example.invalid/netpulse")
    monkeypatch.setenv("NETPULSE_DEMO_MODE", "true")
    monkeypatch.setattr(store, "init_schema", lambda: None)
    get_settings.cache_clear()
    with TestClient(app) as client:
        yield client
    get_settings.cache_clear()


def test_diagnostics_accepts_only_configured_ids(demo_client):
    assert demo_client.post("/api/v1/services/unknown/diagnostics").status_code == 404
    assert demo_client.post("/api/v1/services/1/diagnostics").status_code == 422
    service = demo_client.get("/api/v1/services").json()[0]
    response = demo_client.post(f"/api/v1/services/{service['id']}/diagnostics")
    assert response.status_code == 200
    assert [check["kind"] for check in response.json()["checks"]] == ["dns", "tcp", "http"]
    assert all(check["simulated"] for check in response.json()["checks"])


def test_checks_require_a_bounded_time_window(demo_client, monkeypatch):
    assert demo_client.get("/api/v1/checks", params={"hours": 169}).status_code == 422
    monkeypatch.setattr(store, "list_checks", lambda hours, ids, simulated: ([], True))
    response = demo_client.get("/api/v1/checks", params={"hours": 1})
    assert response.json() == []
    assert response.headers["X-NetPulse-Truncated"] == "true"


@pytest.mark.parametrize("url", [
    "http://user:password@example.com/",
    "https://example.com/health?token=secret",
    "ftp://example.com/",
    "https://example.com:0/",
])
def test_operator_target_rejects_invalid_urls(url):
    with pytest.raises(ValueError):
        parse_target({"id": "example", "name": "Example", "url": url})


def test_postgres_alert_threshold_deduplication_and_recovery(monkeypatch):
    test_url = os.getenv("NETPULSE_TEST_DATABASE_URL")
    if not test_url:
        pytest.skip("Set NETPULSE_TEST_DATABASE_URL to run against disposable PostgreSQL")
    monkeypatch.setenv("NETPULSE_DATABASE_URL", test_url)
    get_settings.cache_clear()
    service_id = f"test-{uuid4().hex[:12]}"

    def record(index, ok, latency=None):
        from datetime import timedelta

        result = CheckResult(
            service_id=service_id, checked_at=now + timedelta(milliseconds=index),
            kind="http", ok=ok, latency_ms=latency, detail="Test result",
        )
        store.save_cycle([result], 500)
        return result

    now = datetime.now(timezone.utc)
    try:
        store.init_schema()
        record(0, False)
        record(1, False)
        assert store.list_alerts(24, [service_id], False)[0] == []
        third = record(2, False)
        record(3, False)
        store.save_cycle([third], 500)
        during = store.list_alerts(24, [service_id], False)[0]
        assert len(during) == 1 and during[0].rule == "http_down" and during[0].resolved_at is None
        record(4, True, 700)
        record(5, True, 85)
        history = store.list_alerts(24, [service_id], False)[0]
        assert {alert.rule for alert in history} == {"http_down", "slow_http"}
        assert all(alert.resolved_at is not None for alert in history)
        assert len(store.list_checks(24, [service_id], False)[0]) == 6
    finally:
        get_settings.cache_clear()
