from datetime import UTC, datetime

import pandas as pd
import pytest

from netpulse.analytics import (
    checks_frame,
    http_trends,
    latest_http_results,
    service_availability,
    summarize_http,
)


def sample(service: str, at: str, ok: bool, latency: float | None, kind: str = "http") -> dict:
    return {
        "checked_at": at,
        "service_id": service,
        "kind": kind,
        "ok": ok,
        "latency_ms": latency,
        "simulated": True,
    }


def test_availability_counts_failures_but_latency_excludes_them():
    checks = checks_frame(
        [
            sample("api", "2026-12-13T10:00:00Z", True, 10),
            sample("api", "2026-12-13T10:05:00Z", True, 30),
            sample("api", "2026-12-13T10:10:00Z", False, 900),
            sample("api", "2026-12-13T10:15:00Z", False, None),
        ]
    )
    summary = summarize_http(checks)
    assert summary.samples == 4
    assert summary.failures == 2
    assert summary.availability_pct == 50
    assert summary.average_latency_ms == 20
    assert summary.p95_latency_ms == pytest.approx(29)


def test_empty_and_all_failed_windows_keep_missing_latency_distinct():
    no_checks = checks_frame([])
    empty = summarize_http(no_checks)
    assert empty.samples == 0
    assert empty.availability_pct is None
    assert empty.p95_latency_ms is None
    assert http_trends(no_checks, "5min").empty
    assert service_availability(no_checks).empty

    failures = checks_frame([sample("api", "2026-12-13T10:00:00Z", False, 300)])
    summary = summarize_http(failures)
    assert summary.availability_pct == 0
    assert summary.failures == 1
    assert summary.average_latency_ms is None
    assert summary.p95_latency_ms is None


def test_latest_http_ignores_newer_dns_and_accepts_mixed_utc_timestamps():
    checks = checks_frame(
        [
            sample("api", "2026-12-13T11:00:00+01:00", True, 19),
            sample("api", "2026-12-13T10:00:00.010Z", False, 21),
            sample("api", "2026-12-13T10:01:00Z", True, 3, "dns"),
            sample("api", "invalid timestamp", True, 10),
        ]
    )
    latest = latest_http_results(checks)
    assert len(latest) == 1
    assert not latest.iloc[0]["ok"]
    assert latest.iloc[0]["checked_at"] == datetime(2026, 12, 13, 10, 0, 0, 10000, tzinfo=UTC)


def test_trends_keep_all_failed_intervals_as_latency_gaps():
    http = checks_frame(
        [
            sample("api", "2026-12-13T10:02:00Z", True, 48),
            sample("api", "2026-12-13T10:03:00Z", False, 300),
            sample("api", "2026-12-13T10:07:00Z", False, None),
            sample("files", "2026-12-13T10:02:00Z", True, 64),
        ]
    )
    trends = http_trends(http, "5min").set_index(["service_id", "time_bucket"])
    first = trends.loc[("api", pd.Timestamp("2026-12-13T10:00:00Z"))]
    outage = trends.loc[("api", pd.Timestamp("2026-12-13T10:05:00Z"))]
    assert first["average_latency_ms"] == 48
    assert first["samples"] == 2
    assert first["failures"] == 1
    assert outage["failures"] == 1
    assert pd.isna(outage["average_latency_ms"])
    availability = service_availability(http).set_index("service_id")
    assert availability.at["api", "availability_pct"] == pytest.approx(100 / 3)
    assert availability.at["files", "availability_pct"] == 100
