<#
.SYNOPSIS  Connectivity diagnostics. Run on a worker laptop to test the path to the coordinator,
           or on the coordinator laptop (no argument) to ask it to test each registered worker.
.EXAMPLE   .\scripts\check_network.ps1 -CoordinatorUrl http://<COORDINATOR-IP>:8000
#>
param([string]$CoordinatorUrl = "")
. "$PSScriptRoot\_common.ps1"
Import-DotEnv
if (-not $CoordinatorUrl) { $CoordinatorUrl = $env:DPQC_COORDINATOR_URL }
Write-Host "== This laptop's IPv4 addresses"; Get-LanAddresses | Format-Table -AutoSize
$uri = [Uri]$CoordinatorUrl
Write-Host "== TCP test to $($uri.Host):$($uri.Port)"
$t = Test-NetConnection -ComputerName $uri.Host -Port $uri.Port -WarningAction SilentlyContinue
Write-Host ("   TcpTestSucceeded = {0}  (ping: {1})" -f $t.TcpTestSucceeded, $t.PingSucceeded)
if (-not $t.TcpTestSucceeded) { Write-Host "   -> Coordinator not running, wrong IP/port, different network, or its firewall blocks the port." }
Write-Host "== GET /health (no auth)"
try { Invoke-RestMethod "$CoordinatorUrl/health" -TimeoutSec 5 | ConvertTo-Json -Compress } catch { Write-Host "   FAILED: $($_.Exception.Message)" }
if ($env:DPQC_AUTH_TOKEN) {
    Write-Host "== Authenticated call to /api/v1/workers"
    try {
        $r = Invoke-RestMethod "$CoordinatorUrl/api/v1/workers" -Headers @{ "X-DPQC-Token" = $env:DPQC_AUTH_TOKEN } -TimeoutSec 5
        $r.workers | Select-Object worker_id, host, port, status, unavailable_reason | Format-Table -AutoSize
        Write-Host "== Coordinator -> worker reachability"
        (Invoke-RestMethod "$CoordinatorUrl/api/v1/workers/check" -Headers @{ "X-DPQC-Token" = $env:DPQC_AUTH_TOKEN }).results | Format-Table -AutoSize
    } catch { Write-Host "   FAILED: $($_.Exception.Message)  (HTTP 401 = token differs between laptops)" }
}
Write-Host "== Firewall rules created by this project"
Get-NetFirewallRule -DisplayName "DPQC*" -ErrorAction SilentlyContinue | Select-Object DisplayName, Enabled, Direction, Action | Format-Table -AutoSize

