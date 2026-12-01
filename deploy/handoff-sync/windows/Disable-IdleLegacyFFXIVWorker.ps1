$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator operator required for this task ACL.' }
$name = 'QuestLog Addon Worker'
$task = Get-ScheduledTask -TaskName $name -TaskPath '\'
if ($task.State -eq 'Running') { throw 'Legacy controller is running; preserved.' }
if ([string]$task.Principal.RunLevel -ne 'Limited' -or [string]$task.Principal.LogonType -ne 'Interactive') {
    throw 'Legacy principal changed; preserved.'
}
$actions = @($task.Actions)
$python = 'C:\Program Files\Python314\python3.14t.exe'
$root = 'C:\Users\Tom\AppData\Local\QuestLogWorkerRuntime'
$knownArguments = @('20261115-worker-bootstrap01', '20261115-addon-path-repair01') | ForEach-Object {
    $folder = Join-Path $root $_
    '"' + (Join-Path $folder 'Run-QuestLogWorkerHidden.vbs') + '" "' + $python + '" "' + (Join-Path $folder 'bootstrap_questlog_workers.py') + '" addon'
}
if ($actions.Count -ne 1 -or $actions[0].Execute -ine (Join-Path $env:SystemRoot 'System32\wscript.exe') -or $actions[0].Arguments -notin $knownArguments) {
    throw 'Unexpected legacy task action; preserved.'
}
$controllers = @(Get-CimInstance Win32_Process | Where-Object {
    ($_.CommandLine -match 'bootstrap_questlog_workers\.py' -and $_.CommandLine -match '--pump\s+addon') -or
    $_.CommandLine -match 'foreground_once\.py'
})
if ($controllers.Count -gt 0) { throw 'Legacy controller process present; preserved.' }
Disable-ScheduledTask -TaskName $name -TaskPath '\' | Out-Null
if ((Get-ScheduledTask -TaskName $name -TaskPath '\').Settings.Enabled) { throw 'Task remains enabled.' }
[pscustomobject]@{status='legacy_ffxiv_task_disabled';task=$name;processes_stopped=$false;workers_started=$false;permissions_changed=$false} | ConvertTo-Json -Compress
