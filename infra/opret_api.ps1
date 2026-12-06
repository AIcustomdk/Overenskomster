# Opretter spørge-API'et i Azure (køres én gang på Hannes pc i PowerShell).
# Kræver: Azure CLI 2.60+ og 'az login' med abonnementet AIcustom.
# Kør fra mappen med repoet:  powershell -ExecutionPolicy Bypass -File infra\opret_api.ps1
#
# Hvad scriptet gør:
#  1. Opretter function-appen func-overenskomster (Flex Consumption, Sweden Central) i rg-overenskomster.
#  2. Giver appen lov til at læse PDF-tekster og føre tællere i lageret stoverenskomster (uden nøgler).
#  3. Giver GitHub (app-identiteten overenskomster-github) lov til at udrulle ny kode til appen.
#  4. Beder om Claude-API-nøglen (vises ikke på skærmen) og gemmer den som indstilling i appen.
#  5. Tillader kald fra overenskomster.aicustom.dk og forhåndsvisningen på claude.ai.

$ErrorActionPreference = "Stop"
$rg       = "rg-overenskomster"
$app      = "func-overenskomster"
$lager    = "stoverenskomster"
$region   = "swedencentral"
$github   = "e0f1fc76-43a0-41ce-a008-64bb0ecd758b"   # app-identiteten overenskomster-github

az account set --subscription "AIcustom"

Write-Host "1/5 Opretter function-app $app ..."
az storage container create --name "deploy-api" --account-name $lager --auth-mode login --only-show-errors | Out-Null
$findes = az functionapp list --resource-group $rg --query "[?name=='$app'] | length(@)" -o tsv
if ($findes -eq "0") {
  az functionapp create --resource-group $rg --name $app --storage-account $lager `
    --flexconsumption-location $region --runtime python --runtime-version 3.11 `
    --deployment-storage-name $lager --deployment-storage-container-name "deploy-api" `
    --deployment-storage-auth-type SystemAssignedIdentity --only-show-errors | Out-Null
}
az functionapp identity assign --resource-group $rg --name $app --only-show-errors | Out-Null
$id = az functionapp identity show --resource-group $rg --name $app --query principalId -o tsv

Write-Host "2/5 Giver appen adgang til lageret ..."
$lagerId = az storage account show --name $lager --resource-group $rg --query id -o tsv
foreach ($rolle in @("Storage Blob Data Contributor", "Storage Table Data Contributor")) {
  az role assignment create --assignee-object-id $id --assignee-principal-type ServicePrincipal `
    --role $rolle --scope $lagerId --only-show-errors | Out-Null
}

Write-Host "3/5 Giver GitHub lov til at udrulle ..."
$appId = az functionapp show --resource-group $rg --name $app --query id -o tsv
az role assignment create --assignee $github --role "Website Contributor" --scope $appId --only-show-errors | Out-Null

Write-Host "4/5 Indstillinger ..."
$nøgle = Read-Host "Indsæt Claude-API-nøglen (starter med sk-ant-)" -AsSecureString
$klar  = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($nøgle))
$salt  = [Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Maximum 256 }) -as [byte[]])
az functionapp config appsettings set --resource-group $rg --name $app --only-show-errors --settings `
  "ANTHROPIC_API_KEY=$klar" "LAGER_URL=https://$lager.blob.core.windows.net" `
  "MODEL=claude-haiku-5-5" "FIND_MODEL=claude-haiku-5-5" "GRATIS_PR_DAG=2" "LOFT_PR_DAG=500" "HASH_SALT=$salt" | Out-Null
$klar = $null

Write-Host "5/5 Tillader kald fra hjemmesiden ..."
foreach ($o in @("https://overenskomster.aicustom.dk", "https://www.claudeusercontent.com", "https://claude.ai")) {
  az functionapp cors add --resource-group $rg --name $app --allowed-origins $o --only-show-errors | Out-Null
}

Write-Host ""
Write-Host "Færdig. API'et svarer på https://$app.azurewebsites.net/api/status, når GitHub har udrullet koden."
