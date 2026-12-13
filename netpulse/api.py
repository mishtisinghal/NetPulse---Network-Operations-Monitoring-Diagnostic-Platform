"""Read-only telemetry API with bounded diagnostics for configured services."""

from contextlib import asynccontextmanager
from typing import Annotated
import asyncio
import logging
import time

from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
import psycopg
from starlette.concurrency import run_in_threadpool

from netpulse import store
from netpulse.checks import diagnose
from netpulse.config import SERVICE_ID, ServiceTarget, get_settings
from netpulse.models import Alert, CheckResult, DiagnosticReport, Service


logger = logging.getLogger(__name__)
Hours = Annotated[int, Query(ge=1, le=168)]
ServiceFilter = Annotated[str | None, Query(pattern=f"^{SERVICE_ID}$")]
ServicePath = Annotated[str, Path(pattern=f"^{SERVICE_ID}$")]


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings()
    await run_in_threadpool(store.init_schema)
    app.state.diagnostic_times = {}
    app.state.diagnostic_slots = asyncio.Semaphore(2)
    yield


app = FastAPI(title="NetPulse API", version="1.0.0", lifespan=lifespan, redoc_url=None)


@app.exception_handler(psycopg.Error)
async def database_failure(request: Request, error: psycopg.Error) -> JSONResponse:
    logger.error("Telemetry storage unavailable (%s)", type(error).__name__)
    return JSONResponse({"detail": "Telemetry storage unavailable"}, status_code=503)


def find_target(service_id: str) -> ServiceTarget:
    for target in get_settings().targets:
        if target.id == service_id:
            return target
    raise HTTPException(status_code=404, detail="Unknown service")


def service_ids(service_id: str | None) -> list[str]:
    return [find_target(service_id).id] if service_id else [target.id for target in get_settings().targets]


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict[str, str]:
    store.ready()
    return {"status": "ready"}


@app.get("/api/v1/services")
def services() -> list[Service]:
    settings = get_settings()
    return [
        Service(id=target.id, name=target.name, host=target.host, port=target.port, simulated=settings.demo_mode)
        for target in settings.targets
    ]


@app.get("/api/v1/checks")
def checks(response: Response, hours: Hours = 24, service_id: ServiceFilter = None) -> list[CheckResult]:
    rows, truncated = store.list_checks(hours, service_ids(service_id), get_settings().demo_mode)
    if truncated:
        response.headers["X-NetPulse-Truncated"] = "true"
    return rows


@app.get("/api/v1/alerts")
def alerts(response: Response, hours: Hours = 24, service_id: ServiceFilter = None) -> list[Alert]:
    rows, truncated = store.list_alerts(hours, service_ids(service_id), get_settings().demo_mode)
    if truncated:
        response.headers["X-NetPulse-Truncated"] = "true"
    return rows


@app.post("/api/v1/services/{service_id}/diagnostics")
async def diagnostics(service_id: ServicePath, request: Request) -> DiagnosticReport:
    target = find_target(service_id)
    settings = get_settings()
    if settings.demo_mode:
        return await diagnose(target, settings)

    now = time.monotonic()
    timestamps = request.app.state.diagnostic_times
    slots = request.app.state.diagnostic_slots
    if now - timestamps.get(service_id, float("-inf")) < 30 or slots.locked():
        raise HTTPException(429, "Diagnostics are busy. Try again soon.", headers={"Retry-After": "30"})

    timestamps[service_id] = now
    async with slots:
        return await diagnose(target, settings)
