# Azure Deployment Guide (Azure Container Apps)

## 1. Create Resource Group & Azure Container Registry (ACR)
```powershell
az group create --name rg-service-desk --location centralindia
az acr create --resource-group rg-service-desk --name <your_acr_name> --sku Basic --admin-enabled true
```

## 2. Build & Push the Production Image via ACR (No Local Docker Required)
```powershell
cd "c:\Service desk\service_desk_agent"
az acr build --registry <your_acr_name> --image service-desk-agent:latest .
```

## 3. Deploy with Bicep (`deploy/azure-container-app.bicep`)
```powershell
az deployment group create `
  --resource-group rg-service-desk `
  --template-file deploy/azure-container-app.bicep `
  --parameters `
    containerImage="<your_acr_name>.azurecr.io/service-desk-agent:latest" `
    acrLoginServer="<your_acr_name>.azurecr.io" `
    acrUsername="<your_acr_name>" `
    acrPassword="<acr_password>" `
    azureOpenAiEndpoint="<AZURE_OPENAI_ENDPOINT>" `
    azureOpenAiApiKey="<AZURE_OPENAI_API_KEY>" `
    manageEngineClientId="<MANAGEENGINE_CLIENT_ID>" `
    manageEngineClientSecret="<MANAGEENGINE_CLIENT_SECRET>" `
    manageEngineRefreshToken="<MANAGEENGINE_REFRESH_TOKEN>" `
    stackExchangeApiKey="<STACKEXCHANGE_API_KEY>" `
    apiAuthKey="<strong_random_api_key>" `
    teamsAppId="12a25177-f225-4d4b-b0e3-f4a5a1590f2c" `
    teamsAppTenantId="9f993c04-433c-4799-8964-ceb340e6df61"
```

## 4. Ingest Knowledge Base into Persistent `/app/data` Volume
```powershell
az containerapp exec `
  --name ai-service-desk-agent `
  --resource-group rg-service-desk `
  --command "python scripts/ingest_documents.py"
```

## 5. Update Teams Manifest Domain
Replace `thimble-snorkel-splotchy.ngrok-free.dev` in `teams_app/manifest.json` with the HTTPS `appUrl` output from Step 3, re-zip `manifest.json`, `color.png`, and `outline.png`, and upload to Microsoft Teams.
