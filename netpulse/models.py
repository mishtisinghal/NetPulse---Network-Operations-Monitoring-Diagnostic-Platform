from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class Service(BaseModel):
    id: str
    name: str
    host: str
    port: int
    simulated: bool


class CheckResult(BaseModel):
    service_id: str
    kind: Literal["dns", "tcp", "http"]
    checked_at: datetime
    ok: bool
    latency_ms: float | None
    status_code: int | None = None
    detail: str
    simulated: bool = False


class Alert(BaseModel):
    id: int
    service_id: str
    rule: Literal["slow_http", "http_down"]
    severity: Literal["warning", "critical"]
    opened_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
    message: str


class DiagnosticReport(BaseModel):
    service_id: str
    checks: list[CheckResult]
    summary: str
