<#
.SYNOPSIS  Start a verification worker (Laptops B, C, D...). Leave this window open.
.EXAMPLE   .\scripts\start_worker.ps1 -CoordinatorUrl http://<COORDINATOR-IP>:8000 -WorkerId laptop-b
#>
param(
    [Parameter(Mandatory = $true)][string]$CoordinatorUrl,
    [int]$Port = 9001,
    [string]$WorkerId = "$($env:COMPUTERNAME)-$Port",
    [string]$AdvertiseHost = "",        # leave empty to auto-detect this laptop's LAN IP
    [int]$VerifyProcesses = 1,           # keep identical on all workers for fair comparisons
    [switch]$EnableFaultInjection
)
. "$PSScriptRoot\_common.ps1"
Assert-Venv; Import-DotEnv; Set-Location $script:Root
if (-not $env:DPQC_AUTH_TOKEN) { throw "DPQC_AUTH_TOKEN missing - run setup_windows.ps1 -Token <coordinator token>" }
$procArgs = @("-m", "dpqc.worker.main", "--coordinator-url", $CoordinatorUrl, "--port", $Port, "--worker-id", $WorkerId,
          "--verify-processes", $VerifyProcesses)
if ($AdvertiseHost) { $procArgs += @("--advertise-host", $AdvertiseHost) }
if ($EnableFaultInjection) { $procArgs += "--enable-fault-injection" }
& $script:Py @procArgs

