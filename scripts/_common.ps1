# Shared helpers (dot-sourced by the other scripts). Not meant to be run directly.
$ErrorActionPreference = "Stop"
$script:Root = Split-Path -Parent $PSScriptRoot
$script:Py = Join-Path $script:Root ".venv\Scripts\python.exe"

function Import-DotEnv {
    $envFile = Join-Path $script:Root ".env"
    if (Test-Path $envFile) {
        Get-Content $envFile | ForEach-Object {
            if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$' -and -not $_.TrimStart().StartsWith("#")) {
                [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], "Process")
            }
        }
    }
}

function Assert-Venv {
    if (-not (Test-Path $script:Py)) {
        throw "Virtual environment not found. Run  .\scripts\setup_windows.ps1  first."
    }
}

function Get-LanAddresses {
    Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } |
        Select-Object InterfaceAlias, IPAddress
}
