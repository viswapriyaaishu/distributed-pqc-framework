<#
.SYNOPSIS  One-time setup on EVERY laptop (coordinator and workers): venv + dependencies + .env
.EXAMPLE   .\scripts\setup_windows.ps1
           .\scripts\setup_windows.ps1 -Token "paste-the-coordinator-token-here"   # on worker laptops
#>
param([string]$Token = "", [switch]$NoDashboardDeps)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root

$pyCmd = $null
foreach ($c in @("py -3", "python")) {
    try { $v = Invoke-Expression "$c --version" 2>&1; if ($v -match "Python 3\.(1[0-9])") { $pyCmd = $c; break } } catch {}
}
if (-not $pyCmd) { throw "Python 3.10+ (64-bit) not found. Install from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'." }
Write-Host "Using: $pyCmd"

if (-not (Test-Path ".venv")) { Invoke-Expression "$pyCmd -m venv .venv" }
& $script:Py -m pip install --upgrade pip

# Install core dependencies and development/test tools.
& $script:Py -m pip install -e ".[dev]"

# Install dashboard dependencies unless explicitly disabled.
if (-not $NoDashboardDeps) {
    & $script:Py -m pip install -e ".[dashboard]"
}

$envFile = Join-Path $script:Root ".env"
if (-not (Test-Path $envFile)) {
    if (-not $Token) {
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $Token = [Convert]::ToBase64String($bytes).Replace("+", "A").Replace("/", "B").Replace("=", "")
    }
    @("DPQC_AUTH_TOKEN=$Token", "DPQC_COORDINATOR_URL=http://127.0.0.1:8000") | Set-Content $envFile -Encoding ASCII
    Write-Host "Created .env  (token: $Token)"
    Write-Host "Copy this SAME token to the other laptops: .\scripts\setup_windows.ps1 -Token <token>"
} else { Write-Host ".env already exists - left unchanged." }

Write-Host "`nThis laptop's IPv4 addresses:"
Get-LanAddresses | Format-Table -AutoSize
& $script:Py -c "import dpqc, pqcrypto, cryptography, falcon_python; from dpqc.crypto import ALGORITHMS; print('Core imports OK'); print('Algorithms:', ', '.join(ALGORITHMS))"
Write-Host "Setup complete. Next: .\scripts\open_firewall.ps1 (as Administrator), then start_coordinator.ps1 / start_worker.ps1"
