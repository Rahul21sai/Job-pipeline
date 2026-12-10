<#
Registers the private daily email workflow on this Windows account.
At uses the computer's local time. Use -WhatIf to preview, -Remove to undo.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param([string]$At = '08:30', [switch]$Remove)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scheduled-task-scope.ps1')

$root = Split-Path -Parent $PSScriptRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = Get-RoleTrailTaskName 'JobFinder-PrivateMorning' $root $identity.User.Value
$exe = Join-Path $root '.venv\Scripts\python.exe'
$arguments = '-m jobfinder.workbench --send'
$tasks = @(Get-RoleTrailRootTasks)
$existing = $tasks | Where-Object { $_.TaskName -ieq $name }
if ($existing) {
    Assert-RoleTrailTaskOwner $existing $identity $root $exe $arguments
}

if ($Remove) {
    if (-not $existing) {
        Write-Host "No scoped scheduled task named '$name' for this checkout."
        $older = Get-RoleTrailActiveTasks $tasks $root $exe $arguments
        if ($older) {
            $names = $older.TaskName -join ', '
            Write-Warning "This checkout has an enabled morning task ($names). Verify its account and action in Task Scheduler before disabling it."
        }
    }
    elseif ($PSCmdlet.ShouldProcess($name, 'Unregister daily task')) {
        Unregister-ScheduledTask -TaskPath '\' -TaskName $name -Confirm:$false
    }
    return
}

if (-not (Test-Path -LiteralPath $exe)) {
    throw 'Run setup.ps1 first to create the project environment.'
}
Assert-RoleTrailNoDuplicateTask $tasks $name $root $exe $arguments

$wrapper = Join-Path $PSScriptRoot 'daily.ps1'
$shell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$dailyArguments = "-NoProfile -ExecutionPolicy Bypass -File `"$wrapper`""
if (Get-RoleTrailActiveTasks $tasks $root $shell $dailyArguments) {
    Write-Warning 'This checkout has a Telegram scan scheduled. Choose one broad scan per day to avoid checking all sources twice.'
}

if ($PSCmdlet.ShouldProcess("$name at $At on this computer", 'Register owner email workflow')) {
    $action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $root -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -Daily -At $At
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskPath '\' -TaskName $name -Trigger $trigger -Action $action `
        -Settings $settings -Principal $principal -Force:([bool]$existing) `
        -Description 'Job discovery, local funding research and private owner email.' | Out-Null
    Write-Host "Registered. Inspect Get-ScheduledTaskInfo -TaskPath '\' -TaskName '$name' for the last run."
}
