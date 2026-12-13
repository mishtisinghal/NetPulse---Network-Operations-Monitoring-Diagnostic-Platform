# NetPulse

NetPulse records DNS, TCP, and HTTP health checks, stores the telemetry in PostgreSQL, and helps operators see when services are slow, unavailable, or recovering. The default demo simulates a service fleet with recurring incidents and recovery so you can explore the dashboard immediately.

## Architecture

```mermaid
flowchart LR
    User[Operator or reviewer] --> UI[Streamlit dashboard]
    UI --> API[FastAPI]
    API --> DB[(PostgreSQL)]
    Worker[Scheduled Python worker] --> DB
    Worker --> Targets[Configured services]
    API -->|Run diagnostics| Targets
    GitHub[GitHub Actions] -->|Test and build image| Registry[Container registry]
    Registry -->|Deploy image| Azure[Azure Container Apps]
```

| Part | Responsibility |
|---|---|
| Python worker | Runs scheduled checks, records UTC timestamps, and replays example history in demo mode |
| PostgreSQL | Stores telemetry and incident history. Updates check results and alert state in one transaction |
| FastAPI | Serves history and alerts, and runs diagnostics for configured services |
| Pandas and Streamlit | Calculate HTTP availability, failure count, and P95 latency, and show trends and incident status |
| Docker and GitHub Actions | Run the same app image with separate API, dashboard, and worker commands. Test and build before publishing |
| Azure | Host the public demo dashboard, private API, scheduled job, and private PostgreSQL with Bicep |

## Run the demo

Requires Docker with Compose. From the Git repository, run these commands in PowerShell with Python available:

```powershell
$password = python -c 'import secrets; print(secrets.token_hex(24))'
(Get-Content .env.example) -replace '^NETPULSE_DB_PASSWORD=$', "NETPULSE_DB_PASSWORD=$password" | Set-Content .env
docker compose up --build -d
docker compose ps
```

Create `.env` once and reuse it with the existing PostgreSQL volume. Use `docker compose down` to stop the app and retain history.

- Dashboard: [localhost:8501](http://localhost:8501)
- API documentation: [localhost:8000/docs](http://localhost:8000/docs)
- Database readiness: [localhost:8000/health/ready](http://localhost:8000/health/ready)

Open the dashboard and select a service or time window. Compare HTTP latency with the alert timeline, then open **Diagnostics** to inspect DNS, TCP, and HTTP individually. The worker seeds demo history on its first run. Incidents appear and resolve as it continues collecting samples.

## Monitor your own services

In a private environment, set `NETPULSE_DEMO_MODE=false` and configure `NETPULSE_TARGETS_JSON` as an array of fixed targets you operate:

```json
[
  {"id": "sample", "name": "Sample Service", "url": "https://service.example.com/health"}
]
```

Use matching settings for the API and worker. Every target has one host and port derived from its URL. NetPulse checks DNS resolution, TCP connect, and whether HTTP returns a 2xx response. It does not follow redirects. Keep the dashboard and API behind access controls when the data describes a private environment.

## What the numbers mean

- **Availability** is successful HTTP checks divided by all HTTP checks in the selected window. It estimates success from samples taken at the worker's location.
- **P95 latency** is the 95th percentile of successful HTTP response times. Failed checks count against availability.
- **Slow HTTP** opens above the configured threshold (500 ms by default). **HTTP down** opens after three consecutive failing HTTP checks. NetPulse stores one open alert per service and rule and records the time it recovers. Alerts appear in the dashboard.
- **Diagnostics** reports the first failing layer and a likely cause. A TCP connection followed by HTTP 503 means the destination accepted the connection and reported an HTTP failure.

## Development and deployment

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Set `NETPULSE_TEST_DATABASE_URL` to a disposable PostgreSQL database to exercise real SQL and alert recovery. The GitHub Actions workflow provides a disposable database and checks the container build. See [Azure deployment](docs/azure.md) for the subscription, Bicep, and GitHub OIDC setup, and [project walkthrough](docs/architecture.md) for design choices and a résumé bullet.

## Git workflow

Start each change from updated `main`, create a feature branch, make a focused commit, and push the branch. A pull request gives you a diff and a CI result to review. Once merged, update your local copy:

```powershell
git switch main
git pull --ff-only origin main
git switch -c feat/my-improvement
```
