<#
.SYNOPSIS
    The wrapper Task Scheduler calls. Runs `jf daily --send` and exits with
    Python's own exit code.

.DESCRIPTION
    Task Scheduler hands a task whatever working directory it likes -- usually
    C:\Windows\System32, and never reliably the repo root -- so nothing in here
    may be relative and nothing may rely on PATH. Every path is resolved from
    this file's own location, and the interpreter is the project venv by absolute
    path (a global Python would fail on imports: Windows long paths are disabled
    on this machine, which is why the venv exists at all).

    stdout and stderr are teed to data/daily.out.log because Task Scheduler
    keeps only an exit code. `jf daily` writes its own one-line summary to
    data/daily.log; this file is the full transcript for the morning something
    looks wrong. Both are already covered by the *.log rule in .gitignore.

.PARAMETER NoSend
    Print the brief instead of pushing it. The scheduled run exists to reach a
    phone, so sending is the default and this is the exception.

.PARAMETER ExtraArgs
    Passed straight through to `jf daily`, e.g. --no-fetch-jds.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\daily.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\daily.ps1 -NoSend
#>
[CmdletBinding()]
param(
    [switch]$NoSend,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs = @()
)

# Not 'Stop': a non-zero exit code from Python is an expected outcome here, not
# a PowerShell error, and this script's contract is to forward it rather than to
# turn it into a terminating exception with a different code.
$ErrorActionPreference = 'Continue'

$here = $PSScriptRoot
if (-not $here) { $here = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $here

$python = Join-Path $root '.venv\Scripts\python.exe'
$entry = Join-Path $root 'jf.py'
$log = Join-Path $root 'data\daily.out.log'

# A missing venv or entry point is the one failure this wrapper can diagnose
# better than Python can, because Python is what is missing.
if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "No interpreter at $python. Run setup.ps1 from $root first."
    exit 1
}
if (-not (Test-Path -LiteralPath $entry)) {
    Write-Error "No jf.py at $entry."
    exit 1
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null

# The console a scheduled task inherits is not UTF-8, and the brief contains em
# dashes and company names like "L'Oreal". jf.py already reconfigures its streams
# to replace rather than raise; this makes it moot.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$jfArgs = @('daily')
if (-not $NoSend) { $jfArgs += '--send' }
if ($ExtraArgs) { $jfArgs += $ExtraArgs }

Set-Location -LiteralPath $root
"=== $(Get-Date -Format 's')  jf $($jfArgs -join ' ')" |
    Out-File -FilePath $log -Append -Encoding utf8

& $python $entry @jfArgs 2>&1 | Tee-Object -FilePath $log -Append

# Captured immediately: any cmdlet run before reading it would overwrite it.
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 1 }
exit $code
