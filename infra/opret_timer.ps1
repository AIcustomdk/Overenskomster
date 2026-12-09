# Kun ASCII-tegn: Windows PowerShell 5.1 laeser filer uden BOM forkert.
# Opretter en lille timer i Azure (Logic App), der starter den natlige hentning kl. 02:37 dansk tid,
# fordi GitHubs egen tidsplan ikke starter koerslen i private repoer.
# Kraever: Azure CLI og 'az login' med abonnementet AIcustom.
# Koer fra mappen med repoet:  powershell -ExecutionPolicy Bypass -File infra\opret_timer.ps1
#
# Hvad scriptet goer:
#  1. Beder om GitHub-noeglen (vises ikke paa skaermen og gemmes ikke paa pc'en).
#  2. Opretter Logic App'en logic-natlig-hentning i rg-overenskomster (Sweden Central).
#  3. Starter den en gang med det samme som test.

$ErrorActionPreference = "Stop"
$rg   = "rg-overenskomster"
$navn = "logic-natlig-hentning"
$mappe = Split-Path -Parent $MyInvocation.MyCommand.Path

az account set --subscription "AIcustom"

Write-Host "0/3 Sikrer at Logic Apps er slaaet til i abonnementet (kan tage et par minutter foerste gang) ..."
az provider register --namespace Microsoft.Logic --wait --only-show-errors
if ($LASTEXITCODE -ne 0) { throw "Kunne ikke slaa Logic Apps til (se fejlen ovenfor). Proev igen om lidt." }

Write-Host "1/3 Indsaet GitHub-noeglen (starter med github_pat_) og tryk Enter:"
$sikker = Read-Host -AsSecureString
$token = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sikker))
if (-not $token.StartsWith("github_pat_")) { throw "Noeglen ser forkert ud. Den skal starte med github_pat_" }

Write-Host "2/3 Opretter $navn ..."
$parm = Join-Path $env:TEMP "timer-parm.json"
@{ '$schema' = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"; contentVersion = "1.0.0.0";
   parameters = @{ githubToken = @{ value = $token } } } | ConvertTo-Json -Depth 5 | Set-Content -Path $parm -Encoding ascii
try {
  az deployment group create --resource-group $rg --name "timer-natlig" `
    --template-file (Join-Path $mappe "timer.json") --parameters "@$parm" --only-show-errors --query "properties.provisioningState" -o tsv
  if ($LASTEXITCODE -ne 0) { throw "Oprettelsen af timeren fejlede (se fejlen ovenfor)." }
} finally {
  Remove-Item $parm -Force -ErrorAction SilentlyContinue
}

Write-Host "3/3 Tester: starter hentningen en gang nu ..."
$sub = az account show --query id -o tsv
az rest --method post --url "https://management.azure.com/subscriptions/$sub/resourceGroups/$rg/providers/Microsoft.Logic/workflows/$navn/triggers/Hver_nat/run?api-version=2016-06-01" --only-show-errors | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Testen kunne ikke startes (se fejlen ovenfor)." }

Write-Host ""
$findes = az resource list --resource-group $rg --resource-type "Microsoft.Logic/workflows" --query "[?name=='$navn'] | length(@)" -o tsv
if ($findes -ne "1") { throw "Timeren blev ikke oprettet. Send skaermbilledet til Claude." }
Write-Host "Faerdig. Timeren starter hentningen hver nat kl. 02:37."
Write-Host "Skriv til Claude i traaden, at scriptet er koert, saa tjekker Claude, at hentningen er startet."
