function Get-RoleTrailTaskName {
    param([string]$Prefix, [string]$Root, [string]$Sid)

    $checkout = [IO.Path]::GetFullPath($Root).TrimEnd([char[]]'\/').ToUpperInvariant()
    $bytes = [Text.Encoding]::UTF8.GetBytes("$Sid`n$checkout")
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $suffix = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').Substring(0, 16)
        return "$Prefix-$suffix"
    }
    finally {
        $sha.Dispose()
    }
}

function Get-RoleTrailRootTasks {
    Get-ScheduledTask | Where-Object { $_.TaskPath -eq '\' }
}

function Test-RoleTrailTaskAction {
    param($Task, [string]$Root, [string]$Executable, [string]$Arguments)

    $actions = @($Task.Actions)
    return ($actions.Count -eq 1 -and
        ([string]$actions[0].WorkingDirectory).TrimEnd([char[]]'\/') -ieq $Root -and
        $actions[0].Execute -ieq $Executable -and
        $actions[0].Arguments -ieq $Arguments)
}

function Assert-RoleTrailTaskOwner {
    param($Task, $Identity, [string]$Root, [string]$Executable, [string]$Arguments)

    $user = $Task.Principal.UserId
    # Windows may display just the account name. Verify the registered SID
    # before accepting a display name that could belong to another domain.
    if ($user -ine $Identity.Name -and $user -ieq $Identity.Name.Split('\')[-1]) {
        $definition = [xml](Export-ScheduledTask -TaskName $Task.TaskName -TaskPath $Task.TaskPath -ErrorAction Stop)
        $user = $definition.Task.Principals.Principal.UserId
    }
    if (($user -ine $Identity.Name -and $user -ine $Identity.User.Value) -or
        -not (Test-RoleTrailTaskAction $Task $Root $Executable $Arguments)) {
        throw "Scheduled task '$($Task.TaskName)' belongs to a different Windows account, checkout or command. Choose a different task name or inspect it in Task Scheduler."
    }
}

function Get-RoleTrailActiveTasks {
    param($Tasks, [string]$Root, [string]$Executable, [string]$Arguments)

    $Tasks | Where-Object {
        $_ -and $_.State -ne 'Disabled' -and
        (Test-RoleTrailTaskAction $_ $Root $Executable $Arguments)
    }
}

function Assert-RoleTrailNoDuplicateTask {
    param($Tasks, [string]$Name, [string]$Root, [string]$Executable, [string]$Arguments)

    $duplicates = Get-RoleTrailActiveTasks $Tasks $Root $Executable $Arguments |
        Where-Object { $_.TaskName -ine $Name }
    if ($duplicates) {
        $names = $duplicates.TaskName -join ', '
        throw "This checkout already has an enabled task for this workflow ($names). Verify its account and action in Task Scheduler, then disable it and wait for any run to finish before registering '$Name'."
    }
}
