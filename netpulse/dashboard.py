"""Streamlit operations console. The browser talks only to Streamlit."""

import os
from collections import Counter
from urllib.parse import quote

import altair as alt
import httpx
import pandas as pd
import streamlit as st

from netpulse.analytics import (
    checks_frame,
    http_trends,
    latest_http_results,
    service_availability,
    summarize_http,
)

API_URL = os.environ.get("NETPULSE_API_URL", "http://127.0.0.1:8000")
RANGES = {
    "Past hour": (1, "5min"),
    "Past 6 hours": (6, "15min"),
    "Past 24 hours": (24, "30min"),
    "Past 3 days": (72, "2h"),
    "Past 7 days": (168, "6h"),
}
LAYERS = {"dns": "DNS resolution", "tcp": "TCP connection", "http": "HTTP response"}
RULES = {"slow_http": "Slow HTTP", "http_down": "HTTP outage"}
ACCENTS = ["#14B8A6", "#6366F1", "#E88635", "#CE5BA8", "#4E91E0", "#A985E5"]


def api_client() -> httpx.Client:
    return httpx.Client(
        base_url=API_URL,
        timeout=httpx.Timeout(20.0, connect=8.0),
        follow_redirects=False,
        trust_env=False,
    )


def read_list(
    client: httpx.Client, path: str, hours: int | None = None
) -> tuple[list[dict], bool]:
    response = client.get(path, params={"hours": hours} if hours else None)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError("Unexpected API response shape")
    return data, response.headers.get("X-NetPulse-Truncated") == "true"


@st.cache_data(ttl=15, max_entries=12, show_spinner=False)
def fetch_overview(hours: int) -> tuple[list[dict], list[dict], list[dict], bool, bool]:
    with api_client() as client:
        services, _ = read_list(client, "/api/v1/services")
        checks, limited_checks = read_list(client, "/api/v1/checks", hours)
        alerts, limited_alerts = read_list(client, "/api/v1/alerts", hours)
    return services, checks, alerts, limited_checks, limited_alerts


def show_time(values: pd.Series) -> pd.Series:
    return (
        pd.to_datetime(values, utc=True, errors="coerce", format="mixed")
        .dt.strftime("%Y-%m-%d %H:%M:%S")
        .fillna("—")
    )


def display_number(value: float | None, suffix: str) -> str:
    return "—" if value is None else f"{value:,.1f}{suffix}"


def show_metrics(http: pd.DataFrame, alerts: list[dict], limited: bool) -> None:
    summary = summarize_http(http)
    open_count = sum(alert["resolved_at"] is None for alert in alerts)
    accuracy_note = "The API capped the sample for this window."
    st.caption(
        f"{summary.samples:,} HTTP samples in this view. "
        + (accuracy_note if limited else "Latency uses successful HTTP checks.")
    )
    cells = st.columns(5)
    metrics = [
        ("Availability", display_number(summary.availability_pct, "%")),
        ("Mean latency", display_number(summary.average_latency_ms, " ms")),
        ("P95 latency", display_number(summary.p95_latency_ms, " ms")),
        ("Failed checks", f"{summary.failures:,}"),
        ("Open alerts", f"{open_count:,}"),
    ]
    for cell, (label, value) in zip(cells, metrics, strict=True):
        cell.metric(label, value, border=True)


def show_service_table(
    services: list[dict], checks: pd.DataFrame, http: pd.DataFrame, service_names: dict[str, str]
) -> None:
    latest = latest_http_results(checks).set_index("service_id")
    availability = service_availability(http).set_index("service_id")
    rows = []
    for service in services:
        key = service["id"]
        sample = latest.loc[key] if key in latest.index else None
        latency = None if sample is None or not sample["ok"] else sample["latency_ms"]
        rows.append(
            {
                "Service": service_names[key],
                "HTTP status": "No samples" if sample is None else ("Up" if sample["ok"] else "Down"),
                "Latest latency (ms)": None if pd.isna(latency) else float(latency),
                "Availability (%)": (
                    float(availability.at[key, "availability_pct"])
                    if key in availability.index
                    else None
                ),
                "Checked at (UTC)": (
                    "—" if sample is None else sample["checked_at"].strftime("%Y-%m-%d %H:%M:%S")
                ),
            }
        )
    st.subheader("Service health")
    st.caption("Status reflects each service’s most recent HTTP check in this time window.")
    st.dataframe(
        rows,
        hide_index=True,
        width="stretch",
        column_config={
            "Latest latency (ms)": st.column_config.NumberColumn(format="%.1f"),
            "Availability (%)": st.column_config.NumberColumn(format="%.1f"),
        },
    )


def show_latency(trends: pd.DataFrame) -> None:
    st.subheader("HTTP latency")
    st.caption("Average successful response time per interval. Hover for sample details.")
    if trends.empty or trends["average_latency_ms"].isna().all():
        st.info("No successful HTTP samples in this time window.")
        return

    chart = (
        alt.Chart(trends)
        .mark_line(point=alt.OverlayMarkDef(size=24), invalid="break-paths-show-domains")
        .encode(
            x=alt.X("time_bucket:T", title="Interval (UTC)", scale=alt.Scale(type="utc")),
            y=alt.Y("average_latency_ms:Q", title="Average latency (ms)"),
            color=alt.Color("service:N", title="Service", scale=alt.Scale(range=ACCENTS)),
            tooltip=[
                alt.Tooltip("interval_label:N", title="Interval (UTC)"),
                alt.Tooltip("service:N", title="Service"),
                alt.Tooltip("average_latency_ms:Q", title="Latency (ms)", format=".1f"),
                alt.Tooltip("samples:Q", title="All interval samples"),
            ],
        )
        .properties(height=280)
    )
    st.altair_chart(chart, width="stretch")


def show_failures(trends: pd.DataFrame) -> None:
    st.subheader("HTTP failures")
    st.caption("Failed HTTP checks per interval, including timeouts and non-success responses.")
    if trends.empty or not trends["failures"].any():
        st.info("No failed HTTP samples in this time window.")
        return
    chart = (
        alt.Chart(trends)
        .mark_bar()
        .encode(
            x=alt.X("time_bucket:T", title="Interval (UTC)", scale=alt.Scale(type="utc")),
            y=alt.Y("failures:Q", title="Failed checks", stack="zero"),
            color=alt.Color("service:N", title="Service", scale=alt.Scale(range=ACCENTS)),
            tooltip=[
                alt.Tooltip("interval_label:N", title="Interval (UTC)"),
                alt.Tooltip("service:N", title="Service"),
                alt.Tooltip("failures:Q", title="Failures"),
            ],
        )
        .properties(height=240)
    )
    st.altair_chart(chart, width="stretch")


def show_availability(http: pd.DataFrame, service_names: dict[str, str]) -> None:
    st.subheader("Availability by service")
    st.caption("Share of sampled HTTP checks that passed for each service in this window.")
    availability = service_availability(http).assign(
        service=lambda frame: frame["service_id"].map(service_names)
    )
    if availability.empty:
        st.info("No HTTP samples available to compare.")
        return

    chart = (
        alt.Chart(availability)
        .mark_bar(cornerRadiusEnd=3, size=20, color="#14B8A6")
        .encode(
            y=alt.Y("service:N", title=None, sort="x"),
            x=alt.X(
                "availability_pct:Q", title="Availability (%)", scale=alt.Scale(domain=[0, 100])
            ),
            tooltip=[
                alt.Tooltip("service:N", title="Service"),
                alt.Tooltip("availability_pct:Q", title="Availability (%)", format=".2f"),
                alt.Tooltip("samples:Q", title="HTTP samples"),
            ],
        )
        .properties(height=max(130, len(availability) * 30))
    )
    st.altair_chart(chart, width="stretch")


def show_check_log(checks: pd.DataFrame, service_names: dict[str, str]) -> None:
    st.subheader("Recent checks")
    st.caption("Inspect individual DNS, TCP and HTTP samples. The table shows up to 200 matching rows.")
    protocol, outcome = st.columns(2)
    kinds = protocol.multiselect("Check types", list(LAYERS), default=list(LAYERS))
    status = outcome.selectbox("Outcome", ["All checks", "Passed", "Failed"])
    filtered = checks.loc[checks["kind"].isin(kinds)]
    if status != "All checks":
        filtered = filtered.loc[filtered["ok"].eq(status == "Passed")]
    if filtered.empty:
        st.info("No checks match these filters.")
        return

    filtered = filtered.head(200)
    st.dataframe(
        pd.DataFrame(
            {
                "Checked at (UTC)": show_time(filtered["checked_at"]),
                "Service": filtered["service_id"].map(service_names),
                "Check": filtered["kind"].str.upper(),
                "Outcome": filtered["ok"].map({True: "Passed", False: "Failed"}),
                "Latency (ms)": filtered["latency_ms"],
                "HTTP code": pd.to_numeric(filtered["status_code"], errors="coerce").astype("Int64"),
                "Detail": filtered["detail"],
            }
        ),
        hide_index=True,
        width="stretch",
        column_config={"Latency (ms)": st.column_config.NumberColumn(format="%.1f")},
    )


def show_alerts(alerts: list[dict], service_names: dict[str, str], limited: bool) -> None:
    st.subheader("Alert history")
    st.caption("Incidents open after repeated HTTP failures or a slow successful response. Recovery closes the incident.")
    if limited:
        st.warning("The API capped the alert list. Choose a shorter time window to see a narrower history.")
    desired_status = st.radio("Incident status", ["All", "Open", "Resolved"], horizontal=True)
    rows = pd.DataFrame(alerts)
    if desired_status != "All" and not rows.empty:
        rows = rows.loc[rows["resolved_at"].isna().eq(desired_status == "Open")]
    if rows.empty:
        st.info("No incidents match these filters.")
        return

    rows = rows.sort_values(["resolved_at", "opened_at"], na_position="first", ascending=False)
    st.dataframe(
        pd.DataFrame(
            {
                "Incident": rows["rule"].map(RULES).fillna(rows["rule"]),
                "Service": rows["service_id"].map(service_names),
                "Severity": rows["severity"].str.capitalize(),
                "Status": rows["resolved_at"].isna().map({True: "Open", False: "Resolved"}),
                "Opened (UTC)": show_time(rows["opened_at"]),
                "Updated (UTC)": show_time(rows["updated_at"]),
                "Resolved (UTC)": show_time(rows["resolved_at"]),
                "Details": rows["message"],
            }
        ),
        hide_index=True,
        width="stretch",
    )


def show_diagnostics(services: list[dict], service_names: dict[str, str]) -> None:
    st.subheader("Diagnose a service")
    st.caption("Inspect DNS, TCP and HTTP results in order to narrow down where a service fails.")
    target = st.selectbox(
        "Monitored service", [service["id"] for service in services], format_func=service_names.get
    )
    if st.button("Run diagnostics", type="primary", disabled=target is None):
        st.session_state.pop("diagnostic_result", None)
        st.session_state.pop("diagnostic_error", None)
        try:
            with st.spinner("Checking service layers…"), api_client() as client:
                response = client.post(f"/api/v1/services/{quote(target, safe='')}/diagnostics")
                response.raise_for_status()
                report = response.json()
            if not isinstance(report, dict) or report.get("service_id") != target:
                raise ValueError("Unexpected diagnostics response")
            st.session_state["diagnostic_result"] = report
        except httpx.HTTPStatusError as exc:
            message = "Diagnostics could not complete. Try again shortly."
            if exc.response.status_code == 429:
                message = "This service was checked recently. Wait briefly and try again."
            st.session_state["diagnostic_error"] = (target, message)
        except (httpx.RequestError, ValueError):
            st.session_state["diagnostic_error"] = (
                target,
                "Diagnostics could not complete. Try again shortly.",
            )

    error = st.session_state.get("diagnostic_error")
    if error and error[0] == target:
        st.warning(error[1])
    result = st.session_state.get("diagnostic_result")
    if result is None or result["service_id"] != target:
        return

    checks = sorted(result["checks"], key=lambda row: list(LAYERS).index(row["kind"]))
    with st.container(border=True):
        st.markdown("**Diagnostic summary**")
        st.text(result["summary"])
        if any(check["simulated"] for check in checks):
            st.caption("Simulated result. No external requests were sent.")
        st.dataframe(
            [
                {
                    "Layer": LAYERS[check["kind"]],
                    "Result": "Passed" if check["ok"] else "Failed",
                    "Latency (ms)": check["latency_ms"],
                    "HTTP code": check["status_code"],
                    "Detail": check["detail"],
                }
                for check in checks
            ],
            hide_index=True,
            width="stretch",
            column_config={"Latency (ms)": st.column_config.NumberColumn(format="%.1f")},
        )


def main() -> None:
    st.set_page_config(page_title="NetPulse | Service monitoring", page_icon="📡", layout="wide")
    st.title("NetPulse")
    st.caption("Network & service monitoring")

    with st.sidebar:
        st.subheader("Monitoring view")
        interval = st.selectbox("Time window", list(RANGES), index=2)
        hours, bucket = RANGES[interval]
        if st.button("Refresh telemetry", width="stretch"):
            fetch_overview.clear(hours)
        st.caption("Times are displayed in UTC.")

    try:
        with st.spinner("Loading monitoring data…"):
            services, records, alerts, limited_checks, limited_alerts = fetch_overview(hours)
    except (httpx.HTTPError, ValueError):
        st.error("NetPulse couldn’t reach its telemetry API. Refresh in a moment.")
        return

    if not services:
        st.info("There are no services configured for monitoring.")
        return

    if all(service["simulated"] for service in services):
        st.info("Portfolio demo · Telemetry, alerts and diagnostics are simulated.")
    elif any(service["simulated"] for service in services):
        st.info("This instance includes both live and simulated services.")
    else:
        st.caption("Live telemetry from configured services.")

    name_counts = Counter(service["name"] for service in services)
    service_names = {
        service["id"]: service["name"]
        if name_counts[service["name"]] == 1
        else f"{service['name']} ({service['id']})"
        for service in services
    }
    with st.sidebar:
        requested = st.multiselect(
            "Services", list(service_names), format_func=service_names.get,
            placeholder="All monitored services",
        )
        st.caption("Leave Services empty to include every service.")

    selected = set(requested or service_names)
    services_in_view = [service for service in services if service["id"] in selected]
    checks = checks_frame(record for record in records if record["service_id"] in selected)
    http = checks.loc[checks["kind"].eq("http")]
    alerts_in_view = [alert for alert in alerts if alert["service_id"] in selected]
    trends = http_trends(http, bucket).assign(
        service=lambda frame: frame["service_id"].map(service_names),
        interval_label=lambda frame: frame["time_bucket"].dt.strftime("%b %d, %H:%M"),
    )

    show_metrics(http, alerts_in_view, limited_checks)
    if limited_checks:
        st.warning("Results use the newest available samples. Select a shorter window for complete coverage.")
    if limited_alerts:
        st.caption("The alert count uses only the latest incidents returned by the API.")
    overview, incidents, diagnostics, check_log = st.tabs(
        ["Overview", "Alerts", "Diagnostics", "Check log"]
    )
    with overview:
        show_service_table(services_in_view, checks, http, service_names)
        left, right = st.columns([3, 2])
        with left:
            show_latency(trends)
        with right:
            show_failures(trends)
        show_availability(http, service_names)
    with incidents:
        show_alerts(alerts_in_view, service_names, limited_alerts)
    with diagnostics:
        show_diagnostics(services_in_view, service_names)
    with check_log:
        show_check_log(checks, service_names)


if __name__ == "__main__":
    main()
