<#
Registers the private daily email workflow on this Windows account.
At uses the computer's local time. Use -WhatIf to preview, -Remove to undo.
#>
[CmdletBinding(SupportsShouldProcess=$true)]
param([string]$At='08:30', [switch]$Remove)
$ErrorActionPreference='Stop'
$name='JobFinder-PrivateMorning'
if ($Remove) {
    if ($PSCmdlet.ShouldProcess($name,'Unregister daily task')) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
    }
    return
}
$root=Split-Path -Parent $PSScriptRoot
$exe=Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "Run setup.ps1 first to create the project environment." }
if (Get-ScheduledTask -TaskName 'JobFinder-DailyBrief' -ErrorAction SilentlyContinue) {
    Write-Warning 'An older Telegram task exists. Choose one broad scan per day to avoid checking all sources twice.'
}
$action=New-ScheduledTaskAction -Execute $exe -WorkingDirectory $root -Argument '-m jobfinder.workbench --send'
$trigger=New-ScheduledTaskTrigger -Daily -At $At
$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
if ($PSCmdlet.ShouldProcess("$name at $At on this computer","Register owner email workflow")) {
    Register-ScheduledTask -TaskName $name -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Description 'Job discovery, local funding research and private owner email.' -Force | Out-Null
    Write-Host 'Registered. Inspect Get-ScheduledTaskInfo -TaskName JobFinder-PrivateMorning for the last run.'
}
