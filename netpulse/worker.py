"""Collect telemetry on a fixed interval in a single worker process."""

import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from time import monotonic

import psycopg

from netpulse import store
from netpulse.checks import demo_checks, run_checks
from netpulse.config import Settings, get_settings

LOG = logging.getLogger("netpulse.worker")


def _seed_demo(settings: Settings) -> int:
    """Generate bounded, chronological telemetry when starting with a blank store."""
    if not settings.demo_mode or store.has_history():
        return 0

    now = datetime.now(UTC)
    interval = settings.interval_seconds
    last_bucket = int(now.timestamp()) // interval * interval
    current_slot = datetime.fromtimestamp(last_bucket, UTC)
    count = min(96, 12 * 60 * 60 // interval)
    history = []
    for step in range(count, 0, -1):
        checked_at = current_slot - timedelta(seconds=step * interval)
        for target in settings.targets:
            history.extend(demo_checks(target, checked_at, interval, settings.slow_ms))
    store.save_cycle(history, settings.slow_ms)
    return count


async def _run(settings: Settings, *, once: bool) -> int:
    initialized = False
    next_prune = 0.0

    while True:
        started = monotonic()
        try:
            if not initialized:
                await asyncio.to_thread(store.init_schema)
                await asyncio.to_thread(store.prune_history, settings.retention_days)
                next_prune = monotonic() + 3_600
                seeded = await asyncio.to_thread(_seed_demo, settings)
                if seeded:
                    LOG.info("Seeded %d synthetic telemetry cycles", seeded)
                initialized = True

            batches = await asyncio.gather(
                *(run_checks(target, settings) for target in settings.targets)
            )
            results = [result for batch in batches for result in batch]
            await asyncio.to_thread(store.save_cycle, results, settings.slow_ms)
            LOG.info(
                "Recorded %d checks across %d services (%d failed)",
                len(results),
                len(batches),
                sum(not result.ok for result in results),
            )

            if monotonic() >= next_prune:
                await asyncio.to_thread(store.prune_history, settings.retention_days)
                next_prune = monotonic() + 3_600
        except psycopg.OperationalError:
            # Connection exceptions may contain credentials or topology.
            LOG.warning("Telemetry database unavailable")
            if once:
                return 1
            await asyncio.sleep(min(settings.interval_seconds, 15))
            continue

        if once:
            return 0

        await asyncio.sleep(max(1, settings.interval_seconds - (monotonic() - started)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Record one cycle and exit.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        return asyncio.run(_run(get_settings(), once=args.once))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
