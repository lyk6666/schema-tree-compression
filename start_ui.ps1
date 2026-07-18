$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$localPython = Join-Path $root ".venv\Scripts\python.exe"
$python = if (Test-Path $localPython) { $localPython } else { "python" }
& $python "$root\run.py" serve --port 8765
