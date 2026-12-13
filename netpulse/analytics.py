"""Pandas transformations for the dashboard's sampled HTTP telemetry."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import pandas as pd

CHECK_FIELDS = [
    "service_id",
    "kind",
    "checked_at",
    "ok",
    "latency_ms",
    "status_code",
    "detail",
    "simulated",
]


@dataclass(frozen=True, slots=True)
class HealthSummary:
    samples: int
    failures: int
    availability_pct: float | None
    average_latency_ms: float | None
    p95_latency_ms: float | None


def checks_frame(records: Iterable[Mapping]) -> pd.DataFrame:
    frame = pd.DataFrame.from_records(records, columns=CHECK_FIELDS)
    frame["checked_at"] = pd.to_datetime(
        frame["checked_at"], format="mixed", errors="coerce", utc=True
    )
    frame["latency_ms"] = pd.to_numeric(frame["latency_ms"], errors="coerce")
    frame["ok"] = frame["ok"].astype("boolean")
    return frame.dropna(subset=["checked_at", "ok"]).sort_values(
        "checked_at", ascending=False, kind="stable"
    )


def latest_http_results(checks: pd.DataFrame) -> pd.DataFrame:
    return checks.loc[checks["kind"].eq("http")].drop_duplicates("service_id")


def summarize_http(http_checks: pd.DataFrame) -> HealthSummary:
    """Use all sampled requests for availability and successful ones for latency."""
    if http_checks.empty:
        return HealthSummary(0, 0, None, None, None)

    success = http_checks["ok"]
    latency = http_checks.loc[success, "latency_ms"].dropna()
    return HealthSummary(
        samples=len(http_checks),
        failures=int((~success).sum()),
        availability_pct=float(success.mean() * 100),
        average_latency_ms=None if latency.empty else float(latency.mean()),
        p95_latency_ms=None if latency.empty else float(latency.quantile(0.95)),
    )


def service_availability(http_checks: pd.DataFrame) -> pd.DataFrame:
    return (
        http_checks.groupby("service_id", as_index=False)
        .agg(availability_pct=("ok", "mean"), samples=("ok", "size"))
        .assign(availability_pct=lambda frame: frame["availability_pct"] * 100)
        .sort_values("availability_pct")
    )


def http_trends(http_checks: pd.DataFrame, bucket: str) -> pd.DataFrame:
    samples = http_checks.assign(
        time_bucket=http_checks["checked_at"].dt.floor(bucket),
        failed=~http_checks["ok"],
        success_latency_ms=http_checks["latency_ms"].where(http_checks["ok"]),
    )
    return samples.groupby(["time_bucket", "service_id"], as_index=False).agg(
        average_latency_ms=("success_latency_ms", "mean"),
        failures=("failed", "sum"),
        samples=("ok", "size"),
    )
