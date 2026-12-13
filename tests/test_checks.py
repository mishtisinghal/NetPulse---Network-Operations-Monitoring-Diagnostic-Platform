import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

from netpulse.checks import demo_checks, diagnose
from netpulse.config import ServiceTarget


@contextmanager
def local_service(status: int):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            self.send_response(status if self.path == "/health" else 200)
            if status == 302 and self.path == "/health":
                self.send_header("Location", "/redirected")
            self.end_headers()

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            yield ServiceTarget(
                id="sample", name="Sample", host="127.0.0.1", port=port,
                url=f"http://127.0.0.1:{port}/health",
            ), paths
        finally:
            server.shutdown()
            thread.join()


def test_diagnostics_locate_application_failure_and_do_not_follow_redirects():
    with local_service(302) as (target, paths):
        settings = SimpleNamespace(demo_mode=False, timeout_seconds=10)
        report = asyncio.run(diagnose(target, settings))

    dns, tcp, http = report.checks
    assert dns.ok and tcp.ok and not http.ok
    assert http.status_code == 302
    assert http.latency_ms is not None
    assert not any(result.simulated for result in report.checks)
    assert "application returned HTTP 302" in report.summary
    assert paths == ["/health"]


def test_demo_replays_reproducible_and_consistent_outages():
    target = ServiceTarget(
        id="sample", name="Sample", host="example.invalid", port=443,
        url="https://example.invalid/",
    )
    start = datetime(2026, 1, 1, tzinfo=UTC)
    samples = [
        demo_checks(target, start + timedelta(minutes=index), 60)
        for index in range(48)
    ]

    assert samples[0] == demo_checks(target, start, 60)
    assert any(not dns.ok and not tcp.ok and not http.ok for dns, tcp, http in samples)
    assert any(dns.ok and tcp.ok and http.status_code == 503 for dns, tcp, http in samples)
    assert any(
        http.ok and http.latency_ms > 500 for _, _, http in samples
    )
    assert all(check.simulated for cycle in samples for check in cycle)
