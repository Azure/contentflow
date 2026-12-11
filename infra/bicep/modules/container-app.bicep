// Container App Module
// Creates a Container App with azd-compatible configuration

@description('Name of the container app')
param name string

@description('Location for the container app')
param location string

@description('Container Apps Environment ID')
param containerAppsEnvId string

@description('Container Registry server')
param containerRegistryServer string

@description('Managed Identity Resource ID')
param managedIdentityId string

@description('Target port for the container')
param targetPort int

@description('Enable external ingress (reachable from outside the Container Apps environment). Defaults to false.')
param externalIngress bool = false

@description('Browser origins allowed to call this app (CORS). Empty disables CORS. Wildcards are not supported.')
param corsAllowedOrigins string[] = []

@description('CPU cores for the container. Defaults to 1.')
param cpuCores int = 1

@description('Memory in GB for the container. Defaults to 2Gi.')
param memoryInGB string = '2Gi'

@description('Liveness probe path. Leave empty to disable the liveness probe.')
param livenessProbePath string = ''

@description('Readiness probe path. Leave empty to disable the readiness probe.')
param readinessProbePath string = ''

@description('Startup probe path. Leave empty to disable the startup probe.')
param startupProbePath string = ''

@description('Seconds the platform waits after SIGTERM before killing the container (drain window).')
@minValue(0)
@maxValue(600)
param terminationGracePeriodSeconds int = 30

@description('Minimum number of replicas. Use at least 1 for apps that run background work.')
@minValue(0)
param minReplicas int = 1

@description('Maximum number of replicas.')
@minValue(1)
param maxReplicas int = 2

@description('Custom scale rules (for example an azureQueue rule). Empty uses an HTTP concurrency rule when maxReplicas > minReplicas.')
param scaleRules array = []

@description('Optional Container Apps authentication (authConfig) settings. Empty disables platform authentication.')
param authConfig object = {}

@description('Environment variables')
param environmentVariables array = []

@description('Tags to apply to resources')
param tags object = {}

@description('Placeholder image to use before azd deploy replaces it')
param placeholderImage string = 'mcr.microsoft.com/k8se/quickstart:latest'

@description('Currently deployed image (azd SERVICE_<NAME>_IMAGE_NAME). Keeps re-provisioning from reverting to the placeholder.')
param image string = ''

var probeDefinitions = [
  {
    type: 'Startup'
    path: startupProbePath
    initialDelaySeconds: 5
    periodSeconds: 5
    failureThreshold: 30
  }
  {
    type: 'Liveness'
    path: livenessProbePath
    initialDelaySeconds: 10
    periodSeconds: 30
    failureThreshold: 3
  }
  {
    type: 'Readiness'
    path: readinessProbePath
    initialDelaySeconds: 5
    periodSeconds: 15
    failureThreshold: 3
  }
]

// Health probes target the application's endpoints, so they are only applied once an application image is
// deployed (the placeholder image listens on another port); azd provision adds them after the first azd deploy
var applicationProbes = [
  for probe in filter(probeDefinitions, p => !empty(p.path)): {
    type: probe.type
    httpGet: {
      path: probe.path
      port: targetPort
    }
    initialDelaySeconds: probe.initialDelaySeconds
    periodSeconds: probe.periodSeconds
    failureThreshold: probe.failureThreshold
  }
]

var probes = empty(image) ? [] : applicationProbes

// Use Azure Verified Module for Container App
module containerApp 'br:mcr.microsoft.com/bicep/avm/res/app/container-app:0.19.0' = {
  name: '${deployment().name}.containerApp'
  params: {
    name: name
    location: location
    tags: tags
    environmentResourceId: containerAppsEnvId
    corsPolicy: empty(corsAllowedOrigins) ? null : {
      allowedOrigins: corsAllowedOrigins
      allowedMethods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS']
      allowedHeaders: ['authorization', 'content-type', 'idempotency-key', 'x-request-id']
      exposeHeaders: ['location', 'retry-after', 'x-correlation-id']
      maxAge: 600
      allowCredentials: false
    }
    containers: [
      {
        name: name
        // Keep the deployed image on re-provision; the placeholder is only used before the first azd deploy
        image: !empty(image) ? image : placeholderImage
        resources: {
          cpu: cpuCores
          memory: memoryInGB
        }
        env: environmentVariables
        probes: probes
      }
    ]
    ingressAllowInsecure: false
    ingressExternal: externalIngress
    ingressTargetPort: targetPort
    ingressTransport: 'auto'
    activeRevisionsMode: 'Single'
    terminationGracePeriodSeconds: terminationGracePeriodSeconds
    authConfig: empty(authConfig) ? null : authConfig
    managedIdentities: {
      userAssignedResourceIds: [ managedIdentityId ]
    }
    registries: [
      {
        server: containerRegistryServer
        identity: managedIdentityId
      }
    ]
    scaleSettings: {
      // No replicas until an application image is deployed: the placeholder cannot pass activation on the app's port
      minReplicas: empty(image) ? 0 : minReplicas
      maxReplicas: maxReplicas
      rules: !empty(scaleRules) ? scaleRules : (maxReplicas > minReplicas ? [
        {
          name: 'http-scaler'
          http: {
            metadata: {
              concurrentRequests: '10'
            }
          }
        }
      ] : [])
    }
  }
}

output resourceId string = containerApp.outputs.resourceId
output name string = containerApp.outputs.name
output fqdn string = containerApp.outputs.fqdn
