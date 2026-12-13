from datetime import timedelta
from types import SimpleNamespace

from netpulse import worker
from netpulse.config import ServiceTarget


def test_seed_demo_replays_chronologically_only_for_an_empty_database(monkeypatch):
    cycles = []
    target = ServiceTarget(
        id="sample", name="Sample", host="example.invalid", port=443,
        url="https://example.invalid/",
    )
    settings = SimpleNamespace(
        demo_mode=True, interval_seconds=60, slow_ms=500, targets=(target,)
    )
    monkeypatch.setattr(worker.store, "has_history", lambda: bool(cycles))
    monkeypatch.setattr(worker.store, "save_cycle", lambda results, _: cycles.extend(results))

    assert worker._seed_demo(settings) == 96
    assert worker._seed_demo(settings) == 0
    assert len(cycles) == 96 * 3
    times = [check.checked_at for check in cycles if check.kind == "http"]
    assert all(
        second - first == timedelta(minutes=1)
        for first, second in zip(times, times[1:])
    )
