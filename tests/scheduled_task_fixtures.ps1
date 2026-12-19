param([string]$Sandbox)

$ErrorActionPreference = 'Stop'
$source = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools'
$first = Join-Path $Sandbox 'first checkout'
$second = Join-Path $Sandbox 'second checkout'
foreach ($root in @($first, $second)) {
    $tools = New-Item -ItemType Directory -Path (Join-Path $root 'tools') -Force
    $venv = New-Item -ItemType Directory -Path (Join-Path $root '.venv\Scripts') -Force
    New-Item -ItemType File -Path (Join-Path $venv.FullName 'python.exe') | Out-Null
    foreach ($name in @('scheduled-task-scope.ps1', 'install-workbench.ps1', 'install-schedule.ps1', 'daily.ps1')) {
        Copy-Item -LiteralPath (Join-Path $source $name) -Destination $tools.FullName
    }
}

# The installers each run in their own script scope. Keep the fake scheduler
# in one place across calls in this dedicated PowerShell process.
$global:RoleTrailScheduleFixture = @{
    Tasks = @()
    Registered = [Collections.Generic.List[object]]::new()
    Removed = [Collections.Generic.List[string]]::new()
}

function Get-ScheduledTask { $global:RoleTrailScheduleFixture.Tasks }

function New-ScheduledTaskAction {
    param($Execute, $Argument, $WorkingDirectory)
    [pscustomobject]@{ Execute = $Execute; Arguments = $Argument; WorkingDirectory = $WorkingDirectory }
}

function New-ScheduledTaskTrigger {
    param([switch]$Daily, $At)
    [pscustomobject]@{ Daily = $Daily; At = $At }
}

function New-ScheduledTaskSettingsSet {
    param(
        [switch]$StartWhenAvailable, $RestartCount, $RestartInterval,
        $ExecutionTimeLimit, $MultipleInstances, [switch]$AllowStartIfOnBatteries,
        [switch]$DontStopIfGoingOnBatteries
    )
    [pscustomobject]@{ StartWhenAvailable = $StartWhenAvailable }
}

function New-ScheduledTaskPrincipal {
    param($UserId, $LogonType, $RunLevel)
    [pscustomobject]@{ UserId = $UserId; LogonType = $LogonType; RunLevel = $RunLevel }
}

function Register-ScheduledTask {
    param($TaskPath, $TaskName, $Action, $Trigger, $Settings, $Principal, $Description, [switch]$Force)
    $global:RoleTrailScheduleFixture.Registered.Add([pscustomobject]@{
        TaskPath = $TaskPath
        TaskName = $TaskName
        Actions = @($Action)
        Principal = $Principal
        State = 'Ready'
        Forced = [bool]$Force
    })
}

function Unregister-ScheduledTask {
    param($TaskPath, $TaskName, [switch]$Confirm)
    $global:RoleTrailScheduleFixture.Removed.Add($TaskName)
}

function Assert-Blocked {
    param([scriptblock]$Command, [string]$Message)
    try {
        & $Command
    }
    catch {
        if ($_.Exception.Message -notlike "*$Message*") { throw }
        return
    }
    throw "Expected installer to report '$Message'."
}

$scheduler = $global:RoleTrailScheduleFixture
$registered = $scheduler.Registered
$removed = $scheduler.Removed
$firstInstaller = Join-Path $first 'tools\install-workbench.ps1'
$secondInstaller = Join-Path $second 'tools\install-workbench.ps1'
. (Join-Path $source 'scheduled-task-scope.ps1')
$firstName = Get-RoleTrailTaskName 'JobFinder-PrivateMorning' $first 'S-1-5-21-1'
$upperFirst = $first.ToUpperInvariant()
if ($firstName -cne (Get-RoleTrailTaskName 'JobFinder-PrivateMorning' $upperFirst 'S-1-5-21-1') -or
    $firstName -eq (Get-RoleTrailTaskName 'JobFinder-PrivateMorning' $first 'S-1-5-21-2')) {
    throw 'Task scope must be stable across path casing and distinct across accounts.'
}

& $firstInstaller -WhatIf
if ($registered.Count) { throw 'Preview registered a task.' }
& $firstInstaller
if ($registered.Count -ne 1) { throw 'The fixture did not record the first registration.' }
$firstTask = $registered[0]
$scheduler.Tasks = @($firstTask)
& $secondInstaller
if ($registered.Count -ne 2) { throw 'The fixture did not record the second registration.' }
$secondTask = $registered[1]
if ($firstTask.TaskName -eq $secondTask.TaskName -or $secondTask.Forced) {
    throw 'Registering a second checkout reused an existing task name.'
}
& $firstInstaller
if ($registered[2].TaskName -ne $firstTask.TaskName -or -not $registered[2].Forced) {
    throw 'Rerunning the installer did not update the matching task.'
}
& $firstInstaller -Remove
if ($removed.Count -ne 1 -or $removed[0] -ne $firstTask.TaskName) {
    throw 'Removal did not target the matching task.'
}
$firstPrincipal = $firstTask.Principal
$firstTask.Principal = [pscustomobject]@{ UserId = 'S-1-5-21-2' }
Assert-Blocked { & $firstInstaller -Remove } 'different Windows account, checkout or command'
if ($removed.Count -ne 1) { throw 'Removal touched a task owned by a different Windows account.' }
$firstTask.Principal = $firstPrincipal

# Windows sometimes exposes only the unqualified account name. Verify
# ownership against the exported SID even if the account names are equal.
function Export-ScheduledTask {
    param($TaskName, $TaskPath, $ErrorAction)
    return "<Task><Principals><Principal><UserId>$script:registeredSid</UserId></Principal></Principals></Task>"
}
$identity = [pscustomobject]@{Name='Domain\Owner'; User=[pscustomobject]@{Value='S-1-5-21-1'}}
$firstTask.Principal = [pscustomobject]@{UserId='Owner'}
$expected = $firstTask.Actions[0]
$script:registeredSid = 'S-1-5-21-1'
Assert-RoleTrailTaskOwner $firstTask $identity $first $expected.Execute $expected.Arguments
$script:registeredSid = 'S-1-5-21-2'
Assert-Blocked {
    Assert-RoleTrailTaskOwner $firstTask $identity $first $expected.Execute $expected.Arguments
} 'different Windows account, checkout or command'
$firstTask.Principal = $firstPrincipal

$firstTask.TaskName = 'JobFinder-PrivateMorning'
Assert-Blocked { & $firstInstaller } 'already has an enabled task'
if ($registered.Count -ne 3) { throw 'A duplicate morning task was registered.' }
$firstTask.State = 'Disabled'
& $firstInstaller
if ($registered.Count -ne 4) { throw 'A disabled legacy task prevented migration.' }

$firstTelegram = Join-Path $first 'tools\install-schedule.ps1'
$secondTelegram = Join-Path $second 'tools\install-schedule.ps1'
& $firstTelegram -TaskName 'JobFinder-DailyBrief'
$legacyTelegram = $registered[4]
$scheduler.Tasks = @($legacyTelegram)
Assert-Blocked { & $firstTelegram } 'already has an enabled task'
Assert-Blocked { & $secondTelegram -TaskName 'JobFinder-DailyBrief' } 'different Windows account, checkout or command'
& $secondTelegram
if ($registered.Count -ne 6 -or $registered[5].TaskName -eq $legacyTelegram.TaskName) {
    throw 'The second checkout could not register its own Telegram task.'
}
