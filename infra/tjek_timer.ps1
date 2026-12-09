# Kun ASCII-tegn. Viser seneste koersel af timeren logic-natlig-hentning og svaret fra GitHub.
# Koer:  powershell -ExecutionPolicy Bypass -File infra\tjek_timer.ps1
az account set --subscription "AIcustom"
$s = az account show --query id -o tsv
$u = "https://management.azure.com/subscriptions/$s/resourceGroups/rg-overenskomster/providers/Microsoft.Logic/workflows/logic-natlig-hentning"
Write-Host "Timeren:"
az rest --method get --url "$u`?api-version=2016-06-01" --query "properties.{tilstand:state,oprettet:createdTime}" -o table
Write-Host "Seneste koersler:"
az rest --method get --url "$u/runs?api-version=2016-06-01" --query "value[0:3].properties.{start:startTime,status:status}" -o table
$r = az rest --method get --url "$u/runs?api-version=2016-06-01" --query "value[0].name" -o tsv
if ($r) {
  Write-Host "Svar fra GitHub i seneste koersel:"
  az rest --method get --url "$u/runs/$r/actions/Start_natlig_hentning?api-version=2016-06-01" --query "properties.{status:status,kode:code,fejl:error.message}" -o table
}
