@description('Azure region for all resources')
param location string = resourceGroup().location

@description('Base name for the Service Desk deployment')
param appName string = 'ai-service-desk-agent'

@description('Container image (e.g., <acr>.azurecr.io/service-desk-agent:latest)')
param containerImage string

@description('Azure Container Registry login server')
param acrLoginServer string

@description('Azure Container Registry username')
param acrUsername string

@secure()
@description('Azure Container Registry password')
param acrPassword string

@description('Azure OpenAI / Foundry endpoint')
param azureOpenAiEndpoint string

@secure()
@description('Azure OpenAI / Foundry API key')
param azureOpenAiApiKey string

@description('Azure OpenAI chat deployment name')
param azureOpenAiChatDeployment string = 'gpt-5.4-nano'

@description('Azure OpenAI embedding deployment name')
param azureOpenAiEmbeddingDeployment string = 'text-embedding-3-small'

@description('ManageEngine base URL')
param manageEngineBaseUrl string = 'https://sdpondemand.manageengine.in'

@description('ManageEngine Client ID')
param manageEngineClientId string

@secure()
@description('ManageEngine Client Secret')
param manageEngineClientSecret string

@secure()
@description('ManageEngine Refresh Token')
param manageEngineRefreshToken string

@secure()
@description('Stack Exchange API key')
param stackExchangeApiKey string = ''

@secure()
@description('API authentication key for /chat and /metrics')
param apiAuthKey string

@description('Teams / Entra ID Client ID')
param teamsAppId string = ''

@description('Teams / Entra ID Tenant ID')
param teamsAppTenantId string = ''

var uniqueSuffix = uniqueString(resourceGroup().id, appName)
var storageName = toLower(take('st${replace(appName, '-', '')}${uniqueSuffix}', 24))
var logAnalyticsName = '${appName}-logs-${uniqueSuffix}'
var envName = '${appName}-env-${uniqueSuffix}'
var shareName = 'servicedeskdata'

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2022-10-01' = {
  name: logAnalyticsName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageName
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-01-01' = {
  parent: storageAccount
  name: 'default'
}

resource dataShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-01-01' = {
  parent: fileService
  name: shareName
  properties: {
    shareQuota: 10
  }
}

resource containerEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: containerEnv
  name: 'data-volume'
  properties: {
    azureFile: {
      accountName: storageAccount.name
      accountKey: storageAccount.listKeys().keys[0].value
      shareName: shareName
      accessMode: 'ReadWrite'
    }
  }
}

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: acrLoginServer
          username: acrUsername
          passwordSecretRef: 'acr-password'
        }
      ]
      secrets: [
        { name: 'acr-password', value: acrPassword }
        { name: 'azure-openai-key', value: azureOpenAiApiKey }
        { name: 'me-client-secret', value: manageEngineClientSecret }
        { name: 'me-refresh-token', value: manageEngineRefreshToken }
        { name: 'se-api-key', value: stackExchangeApiKey }
        { name: 'api-auth-key', value: apiAuthKey }
      ]
    }
    template: {
      containers: [
        {
          name: appName
          image: containerImage
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          volumeMounts: [
            {
              volumeName: 'data-volume'
              mountPath: '/app/data'
            }
          ]
          env: [
            { name: 'AZURE_OPENAI_ENDPOINT', value: azureOpenAiEndpoint }
            { name: 'AZURE_OPENAI_API_KEY', secretRef: 'azure-openai-key' }
            { name: 'AZURE_OPENAI_CHAT_DEPLOYMENT', value: azureOpenAiChatDeployment }
            { name: 'AZURE_OPENAI_EMBEDDING_DEPLOYMENT', value: azureOpenAiEmbeddingDeployment }
            { name: 'USE_LOCAL_EMBEDDINGS', value: 'false' }
            { name: 'CHROMA_DB_PATH', value: '/app/data/chroma_db' }
            { name: 'DATABASE_URL', value: 'sqlite:////app/data/conversations.db' }
            { name: 'MANAGEENGINE_DEPLOYMENT_TYPE', value: 'cloud' }
            { name: 'MANAGEENGINE_BASE_URL', value: manageEngineBaseUrl }
            { name: 'MANAGEENGINE_CLIENT_ID', value: manageEngineClientId }
            { name: 'MANAGEENGINE_CLIENT_SECRET', secretRef: 'me-client-secret' }
            { name: 'MANAGEENGINE_REFRESH_TOKEN', secretRef: 'me-refresh-token' }
            { name: 'MOCK_TICKETING_ENABLED', value: 'false' }
            { name: 'STACKEXCHANGE_ENABLED', value: 'true' }
            { name: 'STACKEXCHANGE_SITE', value: 'superuser' }
            { name: 'STACKEXCHANGE_API_KEY', secretRef: 'se-api-key' }
            { name: 'API_AUTH_KEY', secretRef: 'api-auth-key' }
            { name: 'TEAMS_APP_ID', value: teamsAppId }
            { name: 'TEAMS_APP_TENANT_ID', value: teamsAppTenantId }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/health', port: 8000 }
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/ready', port: 8000 }
              initialDelaySeconds: 10
              periodSeconds: 15
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
  dependsOn: [
    envStorage
  ]
}

output appUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
