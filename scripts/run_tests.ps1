<#  Run the automated test-suite (localhost; the 'physical' tests are skipped unless configured).  #>
param([string]$Marker = "not physical")
. "$PSScriptRoot\_common.ps1"
Assert-Venv; Set-Location $script:Root
& $script:Py -m pytest -m $Marker -v --timeout=240
