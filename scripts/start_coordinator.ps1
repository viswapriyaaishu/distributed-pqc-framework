<#
.SYNOPSIS  Start the coordinator (Laptop A). Leave this window open.
.EXAMPLE   .\scripts\start_coordinator.ps1
           .\scripts\start_coordinator.ps1 -Port 8000 -Policy round_robin
#>
param([int]$Port = 8000, [string]$Policy = "least_outstanding", [string]$BindHost = "0.0.0.0")
. "$PSScriptRoot\_common.ps1"
Assert-Venv; Import-DotEnv; Set-Location $script:Root
if (-not $env:DPQC_AUTH_TOKEN) { throw "DPQC_AUTH_TOKEN missing - run setup_windows.ps1" }
Write-Host "Coordinator will be reachable by workers at:"
Get-LanAddresses | ForEach-Object { Write-Host ("  http://{0}:{1}   ({2})" -f $_.IPAddress, $Port, $_.InterfaceAlias) }
& $script:Py -m dpqc.coordinator.main --host $BindHost --port $Port --policy $Policy
