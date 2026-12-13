#!/usr/bin/env bash
# Run with Azure CLI and Docker authenticated to your student subscription.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

group="${1:?Usage: bash infra/deploy.sh RESOURCE_GROUP AZURE_REGION}"
location="${2:?Usage: bash infra/deploy.sh RESOURCE_GROUP AZURE_REGION}"
[[ "$(az account show --query state -o tsv)" == 'Enabled' ]]

for dependency in docker git openssl python3; do
  command -v "$dependency" >/dev/null
done
docker info >/dev/null
if [[ -n "$(git status --porcelain)" ]]; then
  echo 'Commit the application files before deploying them.' >&2
  exit 1
fi

if [[ "$(az group exists --name "$group")" == 'true' ]]; then
  echo 'Use a fresh resource group. See docs/azure.md to update an existing installation.' >&2
  exit 1
fi

umask 077
parameters="$(mktemp)"
trap 'rm -f -- "$parameters"' EXIT
export NETPULSE_BOOTSTRAP_ADMIN_PASSWORD="$(openssl rand -hex 24)"
export NETPULSE_BOOTSTRAP_APP_PASSWORD="$(openssl rand -hex 24)"
sha="$(git rev-parse HEAD)"

for provider in Microsoft.App Microsoft.DBforPostgreSQL Microsoft.ContainerRegistry Microsoft.Network Microsoft.ManagedIdentity; do
  az provider register --namespace "$provider" --wait --only-show-errors
done
az extension add --name containerapp --upgrade --only-show-errors
az group create --name "$group" --location "$location" --tags project=netpulse environment=portfolio --only-show-errors -o none

write_parameters() {
  python3 - "$parameters" "$@" <<'PY'
import json
import os
import sys

path, *pairs = sys.argv[1:]
values = {}
for pair in pairs:
    key, value = pair.split("=", 1)
    if value.startswith("env:"):
        value = os.environ[value[4:]]
    values[key] = {"value": value}
with open(path, "w", encoding="utf-8") as handle:
    json.dump({"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
               "contentVersion": "1.0.0.0", "parameters": values}, handle)
PY
}

write_parameters location="$location" postgresAdminPassword=env:NETPULSE_BOOTSTRAP_ADMIN_PASSWORD
foundation="$(az deployment group create --name netpulse-foundation --resource-group "$group" \
  --template-file infra/foundation.bicep --parameters "@$parameters" \
  --query properties.outputs --only-show-errors -o json)"

output() {
  python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]]["value"])' "$1" <<<"$foundation"
}
registry="$(output registryName)"
registry_host="$(output registryHost)"
db_host="$(output dbHost)"
az acr config authentication-as-arm update --registry "$registry" --status enabled --only-show-errors -o none
az acr login --name "$registry" --only-show-errors
tag="$registry_host/netpulse:$sha"
docker build --platform linux/amd64 -t "$tag" .
docker push "$tag"
image="$(docker inspect --format='{{index .RepoDigests 0}}' "$tag")"

common=(location="$location" registryName="$registry" image="$image" dbHost="$db_host")
write_parameters "${common[@]}" postgresAdminPassword=env:NETPULSE_BOOTSTRAP_ADMIN_PASSWORD postgresAppPassword=env:NETPULSE_BOOTSTRAP_APP_PASSWORD
az deployment group create --name netpulse-db-bootstrap --resource-group "$group" \
  --template-file infra/bootstrap.bicep --parameters "@$parameters" --only-show-errors -o none
job='netpulse-db-bootstrap'
execution="$(az containerapp job start --name "$job" --resource-group "$group" --query name --only-show-errors -o tsv)"
status=''
for ((attempt=0; attempt<40; attempt++)); do
  status="$(az containerapp job execution show --name "$job" --resource-group "$group" \
    --job-execution-name "$execution" --query properties.status --only-show-errors -o tsv)"
  case "$status" in
    Succeeded|Failed|Stopped|Degraded) break ;;
  esac
  sleep 4
done
# Remove the temporary resource containing the admin credential after execution.
az containerapp job delete --name "$job" --resource-group "$group" --yes --only-show-errors -o none
unset NETPULSE_BOOTSTRAP_ADMIN_PASSWORD
if [[ "$status" != 'Succeeded' ]]; then
  echo "The PostgreSQL role initialization did not complete successfully ($status)." >&2
  exit 1
fi

write_parameters "${common[@]}" postgresAppPassword=env:NETPULSE_BOOTSTRAP_APP_PASSWORD
demo_url="$(az deployment group create --name netpulse-workloads --resource-group "$group" \
  --template-file infra/workloads.bicep --parameters "@$parameters" \
  --query properties.outputs.dashboardUrl.value --only-show-errors -o tsv)"
unset NETPULSE_BOOTSTRAP_APP_PASSWORD

az containerapp job start --name netpulse-monitor --resource-group "$group" --only-show-errors -o none
curl --fail --silent --show-error --retry 8 --retry-all-errors --max-time 30 "$demo_url/_stcore/health"
printf '\nNetPulse dashboard: %s\nRegistry: %s\n' "$demo_url" "$registry"
