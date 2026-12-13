# NetPulse architecture and interview walkthrough

## Follow one check

1. The Python worker reads an operator's target list, then collects DNS, TCP, and HTTP results with bounded timeouts.
2. PostgreSQL stores sampled results with UTC timestamps. The same transaction updates alert history when a threshold is crossed or a service recovers.
3. FastAPI serves only configured service IDs and bounds the history window and response size.
4. Streamlit reads through the API and uses Pandas to calculate percentage availability and P95. An operator can inspect each diagnostic layer from the same dashboard.
5. In Azure, Container Apps runs the UI and API as separate workloads and a scheduled job runs the worker. The PostgreSQL instance accepts private network connections. GitHub Actions tests and builds a versioned image, then uses a scoped Azure identity to publish and deploy when enabled.

## Tradeoffs to explain

| Decision | Reason and limitation |
|---|---|
| Separate worker from the API | Checking continues during quiet periods when the HTTP workloads can scale down. Azure runs the worker as a job to avoid keeping a replica up between collections. |
| Store observations and alerts | Observations support incident analysis. Alerts preserve a start and recovery time and avoid duplicates. PostgreSQL constraints and transactions enforce consistency. |
| Monitor fixed destinations | The dashboard requests diagnostics by service ID and cannot submit a hostname or port. The public demo uses simulated services. |
| Publish one application image | A shared dependency set makes local runs and deployments easy to reproduce. Separate entry points let the components run independently. |
| Deploy to Azure Container Apps | Managed container hosting and scheduled execution fit the scope. The PostgreSQL server and registry can incur costs while the dashboard is idle. |
| Start with threshold rules | Fixed conditions are easy to inspect and test. The dashboard shows alerts. Notification delivery, multi-region probes, and user accounts are natural extensions. |

## Interview demo

1. Show the service list, the time range selector, and the latest availability metrics.
2. Open a historical incident, point to the preceding latency trend, and show when it recovered.
3. Run diagnostics and explain why a failed DNS result points to a different investigation than a working TCP connection followed by a failing HTTP result.
4. Open the GitHub Actions workflow and point out the database-backed test and shared Docker image.
5. Explain where you would add authenticated access and notifications in a real operations deployment.

## Résumé example

> Built NetPulse, a Python monitoring platform that collects DNS, TCP, and HTTP telemetry in PostgreSQL, tracks deduplicated incidents and recovery, and visualizes availability and P95 latency through FastAPI, Pandas, and Streamlit. Packaged the worker, API, and dashboard with Docker and added GitHub Actions CI and Azure infrastructure as code.

Once the Azure deployment is verified, add the live demo link and a line about the scheduled Azure job and OIDC deployment. Keep simulated demo metrics labeled as such.
