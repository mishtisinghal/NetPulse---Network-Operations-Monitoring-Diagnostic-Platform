targetScope = 'resourceGroup'

param location string = resourceGroup().location
param registryName string
param image string
param dbHost string
@secure()
param postgresAdminPassword string
@secure()
param postgresAppPassword string

resource apps 'Microsoft.App/managedEnvironments@2025-01-01' existing = {
  name: 'netpulse-apps'
}

resource imagePullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'netpulse-image-pull'
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: registryName
}

resource bootstrap 'Microsoft.App/jobs@2025-01-01' = {
  name: 'netpulse-db-bootstrap'
  location: location
  tags: { project: 'netpulse', environment: 'portfolio' }
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${imagePullIdentity.id}': {} }
  }
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      replicaRetryLimit: 0
      replicaTimeout: 120
      identitySettings: [{ identity: imagePullIdentity.id, lifecycle: 'None' }]
      registries: [{ server: registry.properties.loginServer, identity: imagePullIdentity.id }]
      secrets: [
        { name: 'admin-password', value: postgresAdminPassword }
        { name: 'app-password', value: postgresAppPassword }
      ]
    }
    template: {
      containers: [
        {
          name: 'bootstrap'
          image: image
          command: ['python', '-c']
          args: [loadTextContent('bootstrap_db.py')]
          env: [
            { name: 'DB_HOST', value: dbHost }
            { name: 'DB_ADMIN_PASSWORD', secretRef: 'admin-password' }
            { name: 'DB_APP_PASSWORD', secretRef: 'app-password' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
    }
  }
}
