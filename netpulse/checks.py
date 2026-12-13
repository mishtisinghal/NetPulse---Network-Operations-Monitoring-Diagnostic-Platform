"""Bounded health checks for operator-configured services."""

import asyncio
import socket
from datetime import UTC, datetime
from time import perf_counter
from zlib import crc32

import httpx

from netpulse.config import ServiceTarget, Settings
from netpulse.models import CheckResult, DiagnosticReport


def _latency_ms(started: float) -> float:
    return round((perf_counter() - started) * 1_000, 2)


async def _check_dns(
    target: ServiceTarget, checked_at: datetime, timeout: float
) -> CheckResult:
    started = perf_counter()
    try:
        async with asyncio.timeout(timeout):
            await asyncio.get_running_loop().getaddrinfo(
                target.host, None, type=socket.SOCK_STREAM
            )
    except TimeoutError:
        return CheckResult(
            service_id=target.id, kind="dns", checked_at=checked_at,
            ok=False, latency_ms=None, detail="DNS lookup timed out.",
        )
    except OSError:
        return CheckResult(
            service_id=target.id, kind="dns", checked_at=checked_at,
            ok=False, latency_ms=None, detail="DNS lookup failed.",
        )
    return CheckResult(
        service_id=target.id, kind="dns", checked_at=checked_at,
        ok=True, latency_ms=_latency_ms(started), detail="Hostname resolved.",
    )


async def _check_tcp(
    target: ServiceTarget, checked_at: datetime, timeout: float
) -> CheckResult:
    started = perf_counter()
    writer = None
    try:
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(target.host, target.port)
            latency = _latency_ms(started)
            writer.close()
            await writer.wait_closed()
    except TimeoutError:
        return CheckResult(
            service_id=target.id, kind="tcp", checked_at=checked_at,
            ok=False, latency_ms=None, detail="TCP connection timed out.",
        )
    except OSError:
        return CheckResult(
            service_id=target.id, kind="tcp", checked_at=checked_at,
            ok=False, latency_ms=None, detail="TCP connection failed.",
        )
    finally:
        if writer is not None and not writer.is_closing():
            writer.close()
    return CheckResult(
        service_id=target.id, kind="tcp", checked_at=checked_at,
        ok=True, latency_ms=latency, detail="TCP connection opened.",
    )


async def _check_http(
    target: ServiceTarget, checked_at: datetime, timeout: float
) -> CheckResult:
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, trust_env=False
            ) as client:
                # Only response headers are needed for health and latency.
                started = perf_counter()
                async with client.stream("GET", target.url) as response:
                    status_code = response.status_code
                    latency = _latency_ms(started)
    except (TimeoutError, httpx.TimeoutException):
        return CheckResult(
            service_id=target.id, kind="http", checked_at=checked_at,
            ok=False, latency_ms=None, detail="HTTP request timed out.",
        )
    except (httpx.RequestError, httpx.InvalidURL):
        return CheckResult(
            service_id=target.id, kind="http", checked_at=checked_at,
            ok=False, latency_ms=None, detail="HTTP request failed before receiving headers.",
        )
    ok = 200 <= status_code < 300
    return CheckResult(
        service_id=target.id, kind="http", checked_at=checked_at,
        ok=ok, latency_ms=latency, status_code=status_code,
        detail="HTTP returned a success status." if ok else "HTTP returned a non-2xx status.",
    )


def demo_checks(
    target: ServiceTarget,
    checked_at: datetime,
    interval_seconds: int,
    slow_ms: float = 500,
) -> list[CheckResult]:
    """Replay one synthetic sample with consistent DNS, TCP, and HTTP outcomes."""
    offset = crc32(target.id.encode("utf-8"))
    phase = (int(checked_at.timestamp()) // interval_seconds + offset) % 24
    dns_ok = phase != 21
    tcp_ok = dns_ok and phase not in {19, 20}
    http_ok = tcp_ok and phase not in {11, 12, 13, 14}
    status = (200 if http_ok else 503) if tcp_ok else None
    baseline = 36 + (offset % 61) + 3 * (phase % 7)
    http_latency = round(slow_ms * 1.25 + 37, 2) if phase in {6, 7, 8} else baseline
    if not http_ok and tcp_ok:
        http_latency = 54 + phase * 2
    detail = "HTTP returned a success status."
    if not tcp_ok:
        detail = "HTTP request failed before receiving headers."
    elif not http_ok:
        detail = "HTTP returned a non-2xx status."

    return [
        CheckResult(
            service_id=target.id, kind="dns", checked_at=checked_at,
            ok=dns_ok, latency_ms=2 + phase % 4 if dns_ok else None,
            detail="Hostname resolved." if dns_ok else "DNS lookup failed.",
            simulated=True,
        ),
        CheckResult(
            service_id=target.id, kind="tcp", checked_at=checked_at,
            ok=tcp_ok, latency_ms=9 + phase % 7 if tcp_ok else None,
            detail="TCP connection opened." if tcp_ok else "TCP connection failed.",
            simulated=True,
        ),
        CheckResult(
            service_id=target.id, kind="http", checked_at=checked_at,
            ok=http_ok, latency_ms=http_latency if tcp_ok else None,
            status_code=status, detail=detail, simulated=True,
        ),
    ]


async def run_checks(target: ServiceTarget, settings: Settings) -> list[CheckResult]:
    checked_at = datetime.now(UTC)
    if settings.demo_mode:
        return demo_checks(
            target, checked_at, settings.interval_seconds, settings.slow_ms
        )
    timeout = settings.timeout_seconds
    return await asyncio.gather(
        _check_dns(target, checked_at, timeout),
        _check_tcp(target, checked_at, timeout),
        _check_http(target, checked_at, timeout),
    )


async def diagnose(target: ServiceTarget, settings: Settings) -> DiagnosticReport:
    checks = await run_checks(target, settings)
    dns, tcp, http = checks
    if http.ok:
        summary = "The service responded successfully over HTTP."
        if not (dns.ok and tcp.ok):
            summary += " A separate connectivity check failed during this run."
    elif not dns.ok:
        summary = "Name resolution failed. Check the configured hostname and the DNS resolver."
    elif not tcp.ok:
        summary = "DNS resolved, but TCP failed. Check the service port, listener, and network path."
    elif http.status_code is not None:
        summary = f"DNS and TCP succeeded. The application returned HTTP {http.status_code}."
    else:
        summary = "DNS and TCP succeeded, but HTTP failed. Check HTTPS configuration and service responsiveness."
    return DiagnosticReport(service_id=target.id, checks=checks, summary=summary)
