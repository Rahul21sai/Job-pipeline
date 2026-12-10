<#
Runs due collection schedules while this Windows user is signed in.
Preview with -WhatIf. Remove just this checkout's task with -Remove.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param([switch]$Remove)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scheduled-task-scope.ps1')
$root = Split-Path -Parent $PSScriptRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = Get-RoleTrailTaskName 'RoleTrail-Collect' $root $identity.User.Value
$exe = Join-Path $root '.venv\Scripts\python.exe'
$arguments = '-m jobfinder.collection --due'
$tasks = @(Get-RoleTrailRootTasks)
$existing = $tasks | Where-Object { $_.TaskName -ieq $name }
if ($existing) {
    Assert-RoleTrailTaskOwner $existing $identity $root $exe $arguments
}
if ($Remove) {
    if ($existing -and $PSCmdlet.ShouldProcess($name, 'Remove collection task')) {
        Unregister-ScheduledTask -TaskPath '\' -TaskName $name -Confirm:$false
    }
    return
}
if (-not (Test-Path -LiteralPath $exe)) {
    throw 'Run setup.ps1 first to create the project environment.'
}
Assert-RoleTrailNoDuplicateTask $tasks $name $root $exe $arguments
if ($PSCmdlet.ShouldProcess($name, 'Check for due collection schedules every five minutes')) {
    $action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $root -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskPath '\' -TaskName $name -Trigger $trigger -Action $action `
        -Settings $settings -Principal $principal -Force:([bool]$existing) `
        -Description 'Checks enabled RoleTrail collection schedules. Reads scoped sources and saves locally.' | Out-Null
    Write-Host "Registered $name. The next poll will pick up due schedules."
}
