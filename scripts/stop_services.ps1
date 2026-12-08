<#  Stop every coordinator / worker / dashboard started from this project on THIS laptop.  #>
. "$PSScriptRoot\_common.ps1"
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -match "dpqc\.(coordinator|worker)\.main|streamlit" }
if (-not $procs) { Write-Host "No DPQC processes running."; return }
foreach ($p in $procs) { Write-Host "Stopping PID $($p.ProcessId): $($p.CommandLine.Substring(0, [Math]::Min(100, $p.CommandLine.Length)))"; Stop-Process -Id $p.ProcessId -Force }
