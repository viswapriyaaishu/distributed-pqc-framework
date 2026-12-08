<#
.SYNOPSIS  Run the experiment suite (A baseline, C worker counts, D algorithms, E network, G policies, optional F fault).
.EXAMPLE   .\scripts\run_experiment.ps1 -CoordinatorUrl http://<COORDINATOR-IP>:8000 -N 5000 -Repeats 3 -Policies round_robin,random,least_outstanding -Fault
#>
param(
    [string]$CoordinatorUrl = "",
    [string[]]$Algorithms = @("Ed25519", "ML-DSA-44", "ML-DSA-65", "ML-DSA-87", "Falcon-512", "Falcon-1024"),
    [int]$N = 1000, [double]$InvalidPct = 5, [int]$Repeats = 3, [int]$BatchSize = 10,
    [int[]]$WorkerCounts = @(), [string[]]$Policies = @(), [switch]$Fault, [string]$SuiteId = ""
)
. "$PSScriptRoot\_common.ps1"
Assert-Venv; Import-DotEnv; Set-Location $script:Root
if (-not $CoordinatorUrl) { $CoordinatorUrl = $env:DPQC_COORDINATOR_URL }
$a = @("-m", "dpqc.benchmark.distributed_runner", "suite", "--coordinator-url", $CoordinatorUrl, "--n", $N,
       "--invalid-pct", $InvalidPct, "--repeats", $Repeats, "--batch-size", $BatchSize, "--algorithms") + $Algorithms
if ($WorkerCounts.Count) { $a += @("--worker-counts") + $WorkerCounts }
if ($Policies.Count) { $a += @("--policies") + $Policies }
if ($Fault) { $a += "--fault" }
if ($SuiteId) { $a += @("--suite-id", $SuiteId) }
& $script:Py @a
Write-Host "`nExport everything from the coordinator's database (run on the coordinator laptop):"
Write-Host "  .\.venv\Scripts\python.exe -m dpqc.storage.export --db results\dpqc.sqlite3 --out results\exports"

