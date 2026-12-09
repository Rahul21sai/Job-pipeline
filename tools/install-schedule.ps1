<#
.SYNOPSIS
    Registers the daily RoleTrail brief as a per-user Windows scheduled task.
    Prints what it registered and the one command that undoes it.

.DESCRIPTION
    ONE TASK, NOT TWO -- and the reason is worth stating, because the design doc
    names two times (§4: "daily 08:00 IST (scheduled)", §3.5: "Digest scheduled
    for 08:30 IST").

    08:30 is a DEADLINE, not a second start time. Peak recruiter activity on
    Indian job portals is 9-11 AM, so the brief has to be on the phone before
    that. `jf daily` is one transaction -- sweep, gate, persist, push -- and the
    newly-eligible watermark only advances when the push actually lands. Splitting
    that across two tasks could only be done two ways, and both are worse:

      * 08:00 scan + 08:30 `jf digest --send` bypasses the watermark entirely,
        so the digest re-lists the same rows every morning. That is precisely the
        failure this design exists to avoid.
      * 08:00 scan + 08:30 second `jf daily` re-runs the whole sweep, doubling a
        few hundred HTTP requests against boards whose own hygiene rule (§6) is
        "poll daily, not hourly".

    So: one trigger at 08:00, which lands the brief around 08:05 on a normal
    morning -- comfortably inside the 08:30 deadline, with 30 minutes of slack
    for a slow sweep. The 08:30 guarantee is then covered by Task Scheduler's own
    retry rather than a second task: -RestartCount 2 -RestartInterval 15min
    re-runs the task when it reports failure, so a run that exits 1 at 08:00
    (dead network, Telegram unreachable) tries again at 08:15 and 08:30. That is
    exactly what `jf daily`'s two-value exit code was defined for, and it is safe
    to repeat because the watermark did not advance on the failed attempt.

    -StartWhenAvailable is the single most important flag here. The engine runs
    on a Windows laptop, so a shut lid at 08:00 is the normal case, not an edge
    case. Without it Task Scheduler simply skips a missed run and the morning is
    silently lost; with it the run fires as soon as the machine is back.

    No elevation needed: the task runs as the current user with an Interactive
    logon type, which is registrable without admin. The cost of Interactive is
    that the run needs the user logged on -- which is what -StartWhenAvailable
    then covers. If registration is denied anyway, the script says so in plain
    words instead of failing obscurely.

.PARAMETER TaskName
    Optional explicit name. The default starts with JobFinder-DailyBrief and
    ends with a suffix for the Windows account and checkout.

.PARAMETER At
    Local start time. Default: 08:00.

.PARAMETER WhatIf
    Print the plan and register nothing.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\install-schedule.ps1 -WhatIf

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\install-schedule.ps1
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidatePattern('^[^\\/*?"<>|:\[\]]+$')]
    [string]$TaskName,
    [string]$At = '08:00'
)

$ErrorActionPreference = 'Stop'

$here = $PSScriptRoot
if (-not $here) { $here = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $here
. (Join-Path $here 'scheduled-task-scope.ps1')
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $TaskName) {
    $TaskName = Get-RoleTrailTaskName 'JobFinder-DailyBrief' $root $identity.User.Value
}

$wrapper = Join-Path $here 'daily.ps1'
$python = Join-Path $root '.venv\Scripts\python.exe'
# Full path to powershell.exe: a scheduled task's action does not get a PATH
# lookup the way an interactive shell does.
$shell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'

foreach ($required in @($wrapper, $python, $shell)) {
    if (-not (Test-Path -LiteralPath $required)) {
        Write-Error "Missing: $required"
        exit 1
    }
}

if (-not (Get-Command Register-ScheduledTask -ErrorAction SilentlyContinue)) {
    Write-Error ("The ScheduledTasks module is unavailable, so this cannot " +
        "register anything. Create the task by hand in taskschd.msc: daily at " +
        "$At, action '$shell', arguments '-NoProfile -ExecutionPolicy Bypass " +
        "-File `"$wrapper`"', and tick 'Run task as soon as possible after a " +
        "scheduled start is missed'.")
    exit 1
}

$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$wrapper`""
$user = $identity.Name
$tasks = @(Get-RoleTrailRootTasks)
$existing = $tasks | Where-Object { $_.TaskName -ieq $TaskName }
if ($existing) {
    Assert-RoleTrailTaskOwner $existing $identity $root $shell $arguments
}
Assert-RoleTrailNoDuplicateTask $tasks $TaskName $root $shell $arguments

if (Get-RoleTrailActiveTasks $tasks $root $python '-m jobfinder.workbench --send') {
    Write-Warning 'This checkout has a private morning email scan scheduled. Choose one broad scan per day to avoid checking all sources twice.'
}

$action = New-ScheduledTaskAction -Execute $shell -Argument $arguments `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 15) `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
# Limited + Interactive is the combination that needs no admin. S4U ("run whether
# the user is logged on or not") would survive a logged-off machine but normally
# requires the 'Log on as a batch job' right, which does need an administrator to
# grant -- so it is deliberately not used here.
$principal = New-ScheduledTaskPrincipal -UserId $user `
    -LogonType Interactive -RunLevel Limited
$description = @(
    'RoleTrail daily brief: sweep every job source, run the eligibility gate,'
    'persist the buckets, then push only the newly-eligible requisitions to'
    'Telegram. Exit 0 = the morning completed, 1 = something in it did not (and'
    'the watermark did not advance, so nothing is lost). Summary in'
    "data\daily.log, transcript in data\daily.out.log."
) -join ' '

$quotedTaskName = $TaskName.Replace("'", "''")
$undo = "Unregister-ScheduledTask -TaskPath '\' -TaskName '$quotedTaskName' -Confirm:`$false"

Write-Host ''
Write-Host '  RoleTrail - daily brief scheduled task'
Write-Host '  ------------------------------------------------------------------'
Write-Host "  name        $TaskName"
Write-Host "  runs as     $user  (Interactive, no admin, not elevated)"
Write-Host "  trigger     daily at $At local time"
Write-Host "  action      $shell"
Write-Host "              $arguments"
Write-Host "  working dir $root"
Write-Host "  command     jf daily --send"
Write-Host '  settings    StartWhenAvailable (a shut lid delays the run, never'
Write-Host '              skips it), retry twice at 15-minute intervals on a'
Write-Host '              non-zero exit so a failed 08:00 send still lands by'
Write-Host "              08:30, 30-minute limit, don't start a second copy"
Write-Host '  ------------------------------------------------------------------'

if ($existing) {
    Write-Host "  note        '$TaskName' already exists and will be replaced."
}

if (-not $PSCmdlet.ShouldProcess($TaskName, 'Register scheduled task')) {
    Write-Host ''
    Write-Host '  -WhatIf: nothing was registered.'
    Write-Host "  To undo after a real run:  $undo"
    Write-Host ''
    return
}

try {
    Register-ScheduledTask -TaskPath '\' -TaskName $TaskName -Action $action `
        -Trigger $trigger -Settings $settings -Principal $principal `
        -Description $description -Force:([bool]$existing) | Out-Null
}
catch {
    Write-Host ''
    Write-Host '  REGISTRATION REFUSED'
    Write-Host "  $($_.Exception.Message)"
    Write-Host ''
    Write-Host '  This task is per-user and should not need an elevated shell.'
    Write-Host '  If the message above is an access denial, group policy on this'
    Write-Host '  machine is restricting task creation. Two ways forward:'
    Write-Host '    1. Re-run this script from an elevated PowerShell'
    Write-Host '       (right-click Windows PowerShell -> Run as administrator).'
    Write-Host '    2. Create it by hand in taskschd.msc with the action and'
    Write-Host "       arguments printed above, and tick 'Run task as soon as"
    Write-Host "       possible after a scheduled start is missed'."
    Write-Host ''
    exit 1
}

Write-Host ''
Write-Host "  registered. First run: tomorrow at $At (or now, with"
Write-Host "  Start-ScheduledTask -TaskPath '\' -TaskName '$quotedTaskName')."
Write-Host "  To undo:  $undo"
Write-Host ''
