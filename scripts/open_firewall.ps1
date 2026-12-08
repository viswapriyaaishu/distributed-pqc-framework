<#
.SYNOPSIS  Allow inbound TCP for the coordinator and/or worker on the LOCAL SUBNET only. RUN AS ADMINISTRATOR.
.EXAMPLE   .\scripts\open_firewall.ps1 -Role coordinator
           .\scripts\open_firewall.ps1 -Role worker -Port 9001
           .\scripts\open_firewall.ps1 -Remove
#>
param([ValidateSet("coordinator", "worker", "dashboard")][string]$Role = "worker", [int]$Port = 0, [switch]$Remove)
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an Administrator PowerShell (right-click PowerShell -> Run as administrator)."
}
if ($Port -eq 0) { $Port = @{ coordinator = 8000; worker = 9001; dashboard = 8501 }[$Role] }
$name = "DPQC $Role TCP $Port"
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if ($Remove) { Write-Host "Removed rule '$name'."; return }
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
    -RemoteAddress LocalSubnet -Profile Private,Domain | Out-Null
Write-Host "Added inbound rule '$name' (TCP $Port, LocalSubnet only, Private/Domain profiles)."
Write-Host "If your Wi-Fi network is classified 'Public', change it to Private (Settings > Network & internet > Wi-Fi > <network> > Network profile type)."
