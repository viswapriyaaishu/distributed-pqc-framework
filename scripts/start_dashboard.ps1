<#  Start the Streamlit dashboard (usually on the coordinator laptop). Opens http://localhost:8501  #>
param([int]$Port = 8501)
. "$PSScriptRoot\_common.ps1"
Assert-Venv; Import-DotEnv; Set-Location $script:Root
$env:PYTHONPATH = $script:Root
& $script:Py -m streamlit run dpqc\dashboard\app.py --server.port $Port --server.address 127.0.0.1
