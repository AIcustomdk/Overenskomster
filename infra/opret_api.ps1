# Kun ASCII-tegn: Windows PowerShell 5.1 laeser filer uden BOM forkert.
# Opretter spoerge-API'et i Azure (koeres en gang paa Hannes pc i PowerShell).
# Kraever: Azure CLI 2.60+ og 'az login' med abonnementet AIcustom.
# Koer fra mappen med repoet:  powershell -ExecutionPolicy Bypass -File infra\opret_api.ps1
#
# Hvad scriptet goer:
#  1. Opretter function-appen func-overenskomster (Flex Consumption, Sweden Central) i rg-overenskomster.
#  2. Giver appen lov til at laese PDF-tekster og foere taellere i lageret stoverenskomster (uden noegler).
#  3. Giver GitHub (app-identiteten overenskomster-github) lov til at udrulle ny kode til appen.
#  4. Beder om Claude-API-noeglen (vises ikke paa skaermen) og gemmer den som indstilling i appen.
#  5. Tillader kald fra overenskomster.aicustom.dk og forhaandsvisningen paa claude.ai.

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
$noegle = Read-Host "Indsaet Claude-API-noeglen (starter med sk-ant-)" -AsSecureString
$klar  = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($noegle))
$salt  = [Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Maximum 256 }) -as [byte[]])
az functionapp config appsettings set --resource-group $rg --name $app --only-show-errors --settings `
  "ANTHROPIC_API_KEY=$klar" "LAGER_URL=https://$lager.blob.core.windows.net" `
  "MODEL=claude-haiku-5-5" "FIND_MODEL=claude-haiku-5-5" "GRATIS_PR_DAG=2" "LOFT_PR_DAG=500" "HASH_SALT=$salt" | Out-Null
$klar = $null

Write-Host "5/5 Tillader kald fra hjemmesiden ..."
foreach ($o in @("https://overenskomstai.dk", "https://www.overenskomstai.dk", "https://overenskomster.aicustom.dk", "https://www.claudeusercontent.com", "https://claude.ai")) {
  az functionapp cors add --resource-group $rg --name $app --allowed-origins $o --only-show-errors | Out-Null
}

Write-Host ""
Write-Host "Faerdig. API'et svarer paa https://$app.azurewebsites.net/api/status, naar GitHub har udrullet koden."
