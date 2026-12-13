#!/usr/bin/env bash
# Run after deploy.sh, signed in with permission to assign roles in the NetPulse group.
set -euo pipefail
group="${1:?Usage: bash infra/configure-cd.sh RESOURCE_GROUP OWNER/REPO}"
repository="${2:?Usage: bash infra/configure-cd.sh RESOURCE_GROUP OWNER/REPO}"
[[ "$repository" =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]]
location="$(az group show --name "$group" --query location -o tsv)"
group_id="$(az group show --name "$group" --query id -o tsv)"
registry="$(az deployment group show --name netpulse-foundation --resource-group "$group" \
  --query properties.outputs.registryName.value -o tsv)"
registry_id="$(az acr show --name "$registry" --resource-group "$group" --query id -o tsv)"
identity_name='netpulse-github-cd'
identity="$(az identity create --name "$identity_name" --resource-group "$group" --location "$location" --only-show-errors -o json)"
get_identity() {
  python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" <<<"$identity"
}
principal="$(get_identity principalId)"
az identity federated-credential create --name github-main --identity-name "$identity_name" \
  --resource-group "$group" --issuer 'https://token.actions.githubusercontent.com' \
  --subject "repo:$repository:ref:refs/heads/main" --audiences api://AzureADTokenExchange --only-show-errors -o none

registry_role() {
  az role assignment create --assignee-object-id "$principal" --assignee-principal-type ServicePrincipal \
    --role "$1" --scope "$registry_id" --only-show-errors -o none
}
registry_role AcrPush
registry_role Reader

# This role can install a new image and monitor Azure provisioning status.
# It omits listSecrets permission and is scoped to the dedicated NetPulse group.
role_name="NetPulse application deployment ($group)"
umask 077
role_file="$(mktemp)"
trap 'rm -f -- "$role_file"' EXIT
python3 - "$role_file" "$group_id" "$role_name" <<'PY'
import json
import sys

path, scope, name = sys.argv[1:]
definition = {
    "Name": name,
    "Description": "Updates NetPulse Container Apps and monitoring job from trusted main builds.",
    "Actions": [
        "Microsoft.App/containerApps/read",
        "Microsoft.App/containerApps/write",
        "Microsoft.App/containerApps/revisions/read",
        "Microsoft.App/jobs/read",
        "Microsoft.App/jobs/write",
        "Microsoft.App/locations/containerappOperationStatuses/read",
        "Microsoft.App/locations/jobOperationStatuses/read",
        "Microsoft.App/managedEnvironments/read",
        "Microsoft.App/managedEnvironments/join/action",
        "Microsoft.ManagedIdentity/userAssignedIdentities/read",
        "Microsoft.ManagedIdentity/userAssignedIdentities/assign/action",
        "Microsoft.Resources/subscriptions/resourceGroups/read",
    ],
    "NotActions": [],
    "AssignableScopes": [scope],
}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(definition, handle)
PY

if [[ "$(az role definition list --name "$role_name" --scope "$group_id" --query 'length(@)' -o tsv)" == 0 ]]; then
  az role definition create --role-definition "$role_file" --only-show-errors -o none
else
  az role definition update --role-definition "$role_file" --only-show-errors -o none
fi
az role assignment create --assignee-object-id "$principal" --assignee-principal-type ServicePrincipal \
  --role "$role_name" --scope "$group_id" --only-show-errors -o none

# These IDs, group names, and resource names are GitHub variables, not passwords.
printf '\nCreate these GitHub Actions repository variables for %s\n\n' "$repository"
printf 'AZURE_CLIENT_ID=%s\n' "$(get_identity clientId)"
printf 'AZURE_TENANT_ID=%s\n' "$(get_identity tenantId)"
printf 'AZURE_SUBSCRIPTION_ID=%s\n' "$(az account show --query id -o tsv)"
printf 'AZURE_RESOURCE_GROUP=%s\n' "$group"
printf 'AZURE_ACR_NAME=%s\n' "$registry"
printf 'AZURE_API_APP=netpulse-api\n'
printf 'AZURE_DASHBOARD_APP=netpulse-dashboard\n'
printf 'AZURE_WORKER_JOB=netpulse-monitor\n'
printf 'AZURE_ENABLED=true\n'
