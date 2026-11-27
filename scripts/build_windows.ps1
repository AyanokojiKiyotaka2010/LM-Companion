$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Python environment not found at $Python. Install the project dependencies first."
}

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name LMCompanion `
    --paths (Join-Path $Root "src") `
    --specpath (Join-Path $env:TEMP "lm-companion-pyinstaller") `
    --distpath (Join-Path $Root "dist") `
    --workpath (Join-Path $Root "build") `
    (Join-Path $Root "src\lm_companion\main.py")

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
