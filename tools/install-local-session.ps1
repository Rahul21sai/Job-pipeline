<#
Start this checkout's local dashboard, collector and preview monitor at user sign-in.
Use -WhatIf for a preview, -Status to inspect, or -Remove to stop and unregister.
#>
[CmdletBinding(SupportsShouldProcess=$true, DefaultParameterSetName='Install')]
param(
    [Parameter(ParameterSetName='Status')][switch]$Status,
    [Parameter(ParameterSetName='Remove')][switch]$Remove
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scheduled-task-scope.ps1')
$root = Split-Path -Parent $PSScriptRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = Get-RoleTrailTaskName 'RoleTrail-Local' $root $identity.User.Value
$exe = Join-Path $root '.venv\Scripts\pythonw.exe'
$python = Join-Path $root '.venv\Scripts\python.exe'
$worker = Join-Path $root 'tools\local_session.py'
$marker = Join-Path $root 'private\local-session.enabled'
$arguments = '-I -X utf8 -u "tools\local_session.py" supervise'
$tasks = @(Get-RoleTrailRootTasks)
$existing = $tasks | Where-Object { $_.TaskName -ieq $name }
if ($existing) {
    Assert-RoleTrailTaskOwner $existing $identity $root $exe $arguments
}
if ($Status) {
    if ($existing) {
        $info = Get-ScheduledTaskInfo -TaskPath '\' -TaskName $name
        [pscustomobject]@{
            TaskName = $name
            State = $existing.State
            LastRun = $info.LastRunTime
            LastTaskResult = $info.LastTaskResult
            Trigger = $existing.Triggers.CimClass.CimClassName
            ExecutionLimit = $existing.Settings.ExecutionTimeLimit
        }
    } else { Write-Host 'No local session task for this checkout.' }
    return
}
if ($Remove) {
    if ($existing -and $PSCmdlet.ShouldProcess($name, 'Stop this workspace and remove its sign-in task')) {
        & $python -I -X utf8 $worker stop
        if ($LASTEXITCODE) { throw 'The session has not finished stopping.' }
        Unregister-ScheduledTask -TaskPath '\' -TaskName $name -Confirm:$false
        if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker }
    }
    return
}
foreach ($file in @($exe, $python, $worker)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw 'Set up the V1 checkout and its virtual environment first.' }
}
Assert-RoleTrailNoDuplicateTask $tasks $name $root $exe $arguments
Assert-RoleTrailNoDuplicateTask $tasks $name $root $python '-m jobfinder.monitor run'
Assert-RoleTrailNoDuplicateTask $tasks $name $root $python '-m jobfinder.collection --due'
if ($existing -and $existing.State -in @('Running', 'Queued')) {
    if (-not (Test-Path -LiteralPath $marker) -and $PSCmdlet.ShouldProcess($marker, 'Connect the existing desktop launcher')) {
        New-Item -ItemType File -Path $marker -Force | Out-Null
    }
    Write-Host "$name is already active."
    return
}
if ($PSCmdlet.ShouldProcess($name, 'Start RoleTrail now and at Windows sign-in, with preview delivery')) {
    $action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $root -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 50 -RestartInterval (New-TimeSpan -Minutes 1) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskPath '\' -TaskName $name -Trigger $trigger -Action $action `
        -Settings $settings -Principal $principal -Force:([bool]$existing) `
        -Description 'RoleTrail local dashboard, scheduled sources and preview alerts for this checkout.' | Out-Null
    New-Item -ItemType File -Path $marker -Force | Out-Null
    Start-ScheduledTask -TaskPath '\' -TaskName $name
    Write-Host "Registered and started $name."
}
