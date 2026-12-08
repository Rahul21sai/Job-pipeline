# Job Finder - one-time setup.
#   powershell -ExecutionPolicy Bypass -File setup.ps1
#
# Deliberately ASCII-only. PowerShell 5.1 reads a BOM-less .ps1 as ANSI, so
# UTF-8 characters (em dashes, box drawing, arrows) are mangled into invalid
# string literals and the whole script fails to parse. Keep it that way.
#
# The venv is not a style preference: Windows long-path support is disabled on
# this machine and the Microsoft Store Python has a 153-character
# site-packages path, which makes `pip install anthropic` fail with
# ModuleNotFoundError on anthropic.types.shared. A project venv shortens the
# path to 74 characters.

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Line { Write-Host ("-" * 62) }

Write-Host ""
Write-Host "Job Finder setup" -ForegroundColor Cyan
Line

# ---- python ----------------------------------------------------------------
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "  python not found on PATH. Install Python 3.11+ first." -ForegroundColor Red
    exit 1
}
Write-Host "  python   $(python --version 2>&1)"

# ---- venv ------------------------------------------------------------------
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    Write-Host "  venv     already present at .venv"
} else {
    Write-Host "  venv     creating .venv ..."
    python -m venv .venv
    if (-not (Test-Path $venvPython)) {
        Write-Host "  failed to create the venv" -ForegroundColor Red
        exit 1
    }
}

# ---- dependencies ----------------------------------------------------------
Write-Host "  deps     installing from requirements.txt ..."
& $venvPython -m pip install --quiet --upgrade pip
& $venvPython -m pip install --quiet -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    Write-Host "  dependency install failed" -ForegroundColor Red
    exit 1
}
Write-Host "  deps     ok"

# ---- .env ------------------------------------------------------------------
if (Test-Path ".env") {
    Write-Host "  .env     already present (not overwritten)"
} else {
    Copy-Item ".env.example" ".env"
    Write-Host "  .env     created from .env.example" -ForegroundColor Yellow
    Write-Host "           add ICA_API_KEY (or ANTHROPIC_API_KEY) before tailoring"
}

# ---- master resume ---------------------------------------------------------
New-Item -ItemType Directory -Force -Path "master" | Out-Null
$masters = @(Get-ChildItem -Path "master" -Filter "*.tex" -ErrorAction SilentlyContinue)
if ($masters.Count -eq 0) {
    Write-Host "  master   no .tex in master\ - save your private resume as master\resume.tex" -ForegroundColor Yellow
} else {
    Write-Host "  master   $($masters.Count) resume(s): $($masters[0].Name) ..."
}

# ---- latex engine ----------------------------------------------------------
# pdflatex is preferred over tectonic: tectonic (XeTeX) emits fi/fl ligature
# glyphs, so extracted text reads "Certified" as "Certi<fi>ed" and an ATS
# matching exact text misses the word. See guards.check_ats_text_fidelity.
$miktexBin = Join-Path $env:LOCALAPPDATA "Programs\MiKTeX\miktex\bin\x64"
$pdflatex = $null
if (Get-Command pdflatex -ErrorAction SilentlyContinue) {
    $pdflatex = "pdflatex (on PATH)"
} elseif (Test-Path (Join-Path $miktexBin "pdflatex.exe")) {
    $pdflatex = "pdflatex (per-user MiKTeX)"
} elseif (Test-Path (Join-Path $miktexBin "miktex-pdflatex.exe")) {
    Write-Host "  latex    MiKTeX present but pdflatex.exe is missing" -ForegroundColor Yellow
    Write-Host "           run:  & '$miktexBin\initexmf.exe' --force --mklinks"
}

if ($pdflatex) {
    Write-Host "  latex    $pdflatex"
} elseif (Test-Path "bin\tectonic.exe") {
    Write-Host "  latex    tectonic only (works, but see the ligature note in README)" -ForegroundColor Yellow
} else {
    Write-Host "  latex    no engine found" -ForegroundColor Yellow
    Write-Host "           best:  winget install --id MiKTeX.MiKTeX --source winget --scope user"
    Write-Host "                  then initexmf --force --mklinks"
    Write-Host "           or:    .venv\Scripts\python.exe jf.py doctor --install-engine"
    Write-Host "           or:    always pass --skip-compile and use Overleaf"
}

# ---- verify ----------------------------------------------------------------
Write-Host ""
Write-Host "  running the test suite (no network, no API spend) ..."
& $venvPython -m pytest tests/ -q
$testsOk = ($LASTEXITCODE -eq 0)

Write-Host ""
Line
if ($testsOk) {
    Write-Host "  setup complete" -ForegroundColor Green
} else {
    Write-Host "  setup finished, but tests failed - see output above" -ForegroundColor Red
}
Write-Host ""
Write-Host "  next:  .venv\Scripts\python.exe jf.py doctor --ping"
Write-Host "         .venv\Scripts\python.exe jf.py serve"
Write-Host ""
if (-not $testsOk) { exit 1 }
