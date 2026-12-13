targetScope = 'resourceGroup'

param location string = resourceGroup().location
param registryName string
param image string
param dbHost string
@secure()
param postgresAppPassword string

var tags = { project: 'netpulse', environment: 'portfolio' }
var environmentName = 'netpulse-apps'
var databaseUrl = 'postgresql://netpulse_app:${uriComponent(postgresAppPassword)}@${dbHost}:5432/netpulse?sslmode=verify-full&sslrootcert=/etc/ssl/certs/ca-certificates.crt'
var backendEnvironment = [
  { name: 'NETPULSE_DATABASE_URL', secretRef: 'database-url' }
  { name: 'NETPULSE_DEMO_MODE', value: 'true' }
  { name: 'NETPULSE_INTERVAL_SECONDS', value: '300' }
  { name: 'NETPULSE_SLOW_MS', value: '500' }
  { name: 'NETPULSE_RETENTION_DAYS', value: '14' }
]

resource apps 'Microsoft.App/managedEnvironments@2025-01-01' existing = {
  name: environmentName
}

resource imagePullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'netpulse-image-pull'
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: registryName
}

var workloadIdentity = {
  type: 'UserAssigned'
  userAssignedIdentities: { '${imagePullIdentity.id}': {} }
}
var identitySettings = [{ identity: imagePullIdentity.id, lifecycle: 'None' }]
var registries = [{ server: registry.properties.loginServer, identity: imagePullIdentity.id }]
var backendSecrets = [{ name: 'database-url', value: databaseUrl }]

resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'netpulse-api'
  location: location
  tags: tags
  identity: workloadIdentity
  properties: {
    managedEnvironmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      maxInactiveRevisions: 3
      ingress: {
        external: false
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      secrets: backendSecrets
      registries: registries
      identitySettings: identitySettings
    }
    template: {
      scale: { minReplicas: 0, maxReplicas: 1 }
      containers: [
        {
          name: 'api'
          image: image
          env: backendEnvironment
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/health/live', port: 8000 }
              periodSeconds: 3
              failureThreshold: 20
            }
            {
              type: 'Readiness'
              httpGet: { path: '/health/ready', port: 8000 }
              periodSeconds: 10
              failureThreshold: 3
            }
            {
              type: 'Liveness'
              httpGet: { path: '/health/live', port: 8000 }
              periodSeconds: 15
              failureThreshold: 3
            }
          ]
        }
      ]
    }
  }
}

resource dashboard 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'netpulse-dashboard'
  location: location
  tags: tags
  identity: workloadIdentity
  properties: {
    managedEnvironmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      maxInactiveRevisions: 3
      ingress: {
        external: true
        targetPort: 8501
        transport: 'auto'
        allowInsecure: false
      }
      registries: registries
      identitySettings: identitySettings
    }
    template: {
      scale: { minReplicas: 0, maxReplicas: 1 }
      containers: [
        {
          name: 'dashboard'
          image: image
          command: ['python', '-m', 'streamlit', 'run', 'netpulse/dashboard.py']
          args: ['--server.address=0.0.0.0', '--server.port=8501', '--server.headless=true']
          env: [
            { name: 'NETPULSE_API_URL', value: 'https://${api.properties.configuration.ingress.fqdn}' }
            { name: 'STREAMLIT_BROWSER_GATHER_USAGE_STATS', value: 'false' }
            { name: 'STREAMLIT_THEME_BASE', value: 'dark' }
            { name: 'STREAMLIT_THEME_BACKGROUND_COLOR', value: '#0A1020' }
            { name: 'STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR', value: '#121D32' }
            { name: 'STREAMLIT_THEME_PRIMARY_COLOR', value: '#46C8B8' }
            { name: 'STREAMLIT_THEME_TEXT_COLOR', value: '#E8F0FF' }
          ]
          resources: { cpu: json('0.5'), memory: '1Gi' }
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/_stcore/health', port: 8501 }
              periodSeconds: 3
              failureThreshold: 20
            }
            {
              type: 'Readiness'
              httpGet: { path: '/_stcore/health', port: 8501 }
              periodSeconds: 10
            }
          ]
        }
      ]
    }
  }
}

resource worker 'Microsoft.App/jobs@2025-01-01' = {
  name: 'netpulse-monitor'
  location: location
  tags: tags
  identity: workloadIdentity
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      scheduleTriggerConfig: {
        cronExpression: '*/5 * * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
      replicaRetryLimit: 0
      replicaTimeout: 180
      registries: registries
      identitySettings: identitySettings
      secrets: backendSecrets
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: image
          command: ['python', '-m', 'netpulse.worker', '--once']
          env: backendEnvironment
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
    }
  }
}

output dashboardUrl string = 'https://${dashboard.properties.configuration.ingress.fqdn}'
