# Deploy NetPulse to Azure

This deployment is a public portfolio demo. It always generates synthetic monitoring data. The Streamlit dashboard runs on Azure Container Apps with HTTPS ingress. It talks to an internal FastAPI app. A scheduled Container Apps job generates telemetry and evaluates alerts every five minutes. PostgreSQL Flexible Server is reachable inside the virtual network on a delegated subnet, and both application connections verify TLS server identity.

Azure Container Registry stores the image privately. The app, dashboard, and worker share one digest. A pull-only Azure managed identity lets each workload fetch it. The database role is created once from a temporary private job, and regular workloads receive a dedicated app credential. GitHub Actions uses OIDC to deploy from `main` with scoped roles. GitHub stores deployment identifiers as repository variables.

## 1. Check subscription and cost

Use the personal Azure for Students subscription. Confirm the region supports Container Apps and PostgreSQL Flexible Server `Standard_B1ms` on your subscription. Availability can vary by region, subscription policy, and quota. These preflight commands show which subscription is selected and whether the PostgreSQL SKU is listed for a region.

```bash
az login
az account list --output table
az account set --subscription '<student subscription name or ID>'
az account show --query '{name:name,state:state}' --output table
az postgres flexible-server list-skus --location centralindia --output table
```

- The dashboard and API scale from zero to one replica each on the Consumption profile. The scheduled worker runs briefly every five minutes. A cold start can make the first visit slower. See [Container Apps billing](https://learn.microsoft.com/azure/container-apps/billing).
- PostgreSQL compute and storage, Basic ACR, private DNS, and Azure network resources can use credits even when no one visits. Check the [Azure Pricing Calculator](https://azure.microsoft.com/pricing/calculator/) for your region and track actual spend in Cost Management. A budget alert helps flag spend. It does not cap it.
- The demo uses one PostgreSQL instance, seven days of database backups, no HA, and no paid log workspace. Azure Activity Log still records administrative events. The application's PostgreSQL telemetry is retained for 14 days. For a long running production deployment, review audit logging, operational alerts, backup requirements, network flow monitoring, egress policy, and user access controls.

## 2. Provision the demo

Run these commands from Bash on a machine with Azure CLI, Docker, Git, openssl, curl, and Python 3. On Windows, a Bash shell that can run Docker and Azure CLI is required. Use a fresh group with a distinct name.

```bash
bash infra/deploy.sh netpulse-demo-rg centralindia
```

The script registers necessary providers, deploys the network, registry, database, and Container Apps environment, then builds and pushes the image. The image build uses Docker because Azure free credit subscriptions may have [ACR Tasks restrictions](https://learn.microsoft.com/azure/container-registry/container-registry-tasks-overview). A temporary job initializes the application database role. The script removes that job, deploys the API, dashboard, and worker, then starts a worker execution and prints the public dashboard URL.

The script generates database passwords locally, passes them as secure deployment parameters, and stores the application connection strings as Container Apps secrets. The database administrator credential is used during provisioning. An operator with the appropriate Azure role can reset that credential in Azure if needed. If provisioning fails, inspect Azure Resource Manager's deployment operations and any job execution status in the dedicated group before retrying. If the temporary database bootstrap job exists, delete it after correcting the deployment because it holds the admin credential.

The supporting templates are [foundation](../infra/foundation.bicep), [database bootstrap](../infra/bootstrap.bicep), and [application workloads](../infra/workloads.bicep). The script assumes a fresh resource group. Use the deployment workflow below for routine application updates.

## 3. Connect GitHub Actions for deployment

From the same CLI session, run this command with your GitHub repository's owner and name spelled exactly as GitHub displays them.

```bash
bash infra/configure-cd.sh netpulse-demo-rg OWNER/REPO
```

This creates a managed identity that trusts GitHub OIDC tokens for `refs/heads/main` in this repository. The identity can push to the registry and update NetPulse workloads. Running this script requires permission to create role definitions and assign roles at the resource group, such as Owner. See [Microsoft's OIDC setup for GitHub Actions](https://learn.microsoft.com/azure/developer/github/connect-from-azure-openid-connect).

In GitHub, open **Settings → Secrets and variables → Actions → Variables** and add the variables printed by the script. Set `AZURE_ENABLED` to `true` last. From the Actions tab, run **NetPulse CI and Azure CD** on `main` to verify the connection.

Each pull request runs tests with PostgreSQL and starts the Docker Compose stack. On `main`, successful CI unlocks the deployment job if enabled. The job builds and pushes the commit's image, deploys it by digest, then probes the dashboard over HTTPS. CI operates without cloud access on pull requests.

## 4. Verify, roll back, or tear down

```bash
az containerapp show -g netpulse-demo-rg -n netpulse-dashboard \
  --query properties.configuration.ingress.fqdn -o tsv
az containerapp job execution list -g netpulse-demo-rg -n netpulse-monitor -o table
```

Open the dashboard and look for synthetic checks, an availability chart, and alert history. Run diagnostics on a selected service to show the simulated DNS, TCP, and HTTP steps. The first job can take a few minutes to finish.

If a deploy regresses, redeploy a known good commit by reverting the change to `main` and letting CI run. For an immediate rollback, update the API, dashboard, and job to the previous trusted digest with `az containerapp update --image` and `az containerapp job update --image`. All three should use the same digest.

To retire the demo, disable `AZURE_ENABLED` in GitHub, export any data you need, and remove the dedicated resource group. Deleting the group removes its database, backups, registry images, and public URL.

```bash
az group delete --name netpulse-demo-rg --yes
```
