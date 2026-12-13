CREATE TABLE IF NOT EXISTS checks (
    service_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('dns', 'tcp', 'http')),
    checked_at TIMESTAMPTZ NOT NULL,
    ok BOOLEAN NOT NULL,
    latency_ms DOUBLE PRECISION CHECK (latency_ms >= 0),
    status_code INTEGER CHECK (status_code BETWEEN 100 AND 599),
    detail TEXT NOT NULL,
    simulated BOOLEAN NOT NULL,
    PRIMARY KEY (service_id, kind, checked_at, simulated)
);

CREATE INDEX IF NOT EXISTS checks_mode_time ON checks (simulated, checked_at DESC);

CREATE TABLE IF NOT EXISTS alerts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    service_id TEXT NOT NULL,
    rule TEXT NOT NULL CHECK (rule IN ('slow_http', 'http_down')),
    severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
    message TEXT NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    resolved_at TIMESTAMPTZ,
    simulated BOOLEAN NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS alerts_one_open
    ON alerts (service_id, rule, simulated) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS alerts_mode_time ON alerts (simulated, updated_at DESC);
