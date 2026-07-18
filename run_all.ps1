$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$localPython = Join-Path $root ".venv\Scripts\python.exe"
$python = if (Test-Path $localPython) { $localPython } else { "python" }
& $python "$root\run.py" compress --token-budget 12000
