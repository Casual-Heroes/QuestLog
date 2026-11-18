[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$step = 'validate_staged_source'
$root = Join-Path $env:LOCALAPPDATA 'QuestLogWorkerRuntime'
$old = Join-Path $root '20261115-worker-bootstrap01'
$new = Join-Path $root '20261115-addon-path-repair01'
$name = 'QuestLog Addon Worker'

function Assert-Hash($Path, $Expected) {
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Expected) {
        throw "Staged file changed; preserved: $Path"
    }
}

try {
    Assert-Hash (Join-Path $old 'bootstrap-manifest.json') '9b6eca2e963c80641d18cc43cfb47f1721a98937c952cfe80061f5f5b692b693'
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $old 'bootstrap-manifest.json') | ConvertFrom-Json
    $pins = @{}
    $manifest.PSObject.Properties | ForEach-Object { $pins[$_.Name] = $_.Value }
    $pins['bootstrap_questlog_workers.py'] = '5a36a6be6755a8d8dfa8ad2996c60eee4025e4d8f7cf232a76459f078d901cc7'
    $pins['addon/tools/dispatcher/rpc.py'] = 'e780c80bc95b4a18268c7b420a6098001283f9788f92d187e326ac87be8d6e29'
    $pins['addon/tools/dispatcher/adapter.py'] = '4941896a972724735141f04a5895b1f7390f2937807e7253e9cdd182ea91cd0b'
    $pins['addon/tools/dispatcher/test_adapter.py'] = '2123a583501cfd88f3345686ad086807adbdda037095c4e185cbd1eaf154eade'
    foreach ($entry in $pins.GetEnumerator()) { Assert-Hash (Join-Path $new $entry.Key) $entry.Value }
    $config = Get-Content -Raw -LiteralPath (Join-Path $new 'native-config.json') | ConvertFrom-Json
    $python = 'C:\Program Files\Python314\python3.14t.exe'
    $binary = 'C:\Users\Tom\AppData\Local\OpenAI\Codex\bin\14b838c1d074ff01\codex.exe'
    $binaryHash = '40ecc3d8b6899afd8f935a8cccb7d53ba41ffd7c199f679e186d30ddd0d0bf39'
    if ($config.desktop_python -ne $python -or $config.addon_python -ne 'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe' -or $config.addon_codex -ne $binary -or $config.addon_codex_sha256 -ne $binaryHash) { throw 'Staged runtime configuration changed; preserved.' }
    Assert-Hash $binary $binaryHash
    $step = 'inspect_existing_task'
    $task = Get-ScheduledTask -TaskName $name -TaskPath '\'
    if ($task.State -eq 'Running') { throw 'Existing controller is running; no forced stop.' }
    if ($task.Principal.UserId -ne 'Tom' -or [string]$task.Principal.LogonType -ne 'Interactive' -or [string]$task.Principal.RunLevel -ne 'Limited') { throw 'Existing Tom/Interactive/Limited principal required; no elevation or account change.' }
    $oldArgs = '"' + (Join-Path $old 'Run-QuestLogWorkerHidden.vbs') + '" "' + $python + '" "' + (Join-Path $old 'bootstrap_questlog_workers.py') + '" addon'
    $newArgs = '"' + (Join-Path $new 'Run-QuestLogWorkerHidden.vbs') + '" "' + $python + '" "' + (Join-Path $new 'bootstrap_questlog_workers.py') + '" addon'
    $execute = Join-Path $env:SystemRoot 'System32\wscript.exe'
    $actions = @($task.Actions)
    if ($actions.Count -ne 1 -or $actions[0].Execute -ine $execute) { throw 'Unexpected task executable; preserved.' }
    $knownOld = $actions[0].Arguments -eq $oldArgs -and $actions[0].WorkingDirectory -ieq $old
    $knownNew = $actions[0].Arguments -eq $newArgs -and $actions[0].WorkingDirectory -ieq $new
    if (-not ($knownOld -or $knownNew)) { throw 'Unexpected task action; preserved.' }
    $action = New-ScheduledTaskAction -Execute $execute -Argument $newArgs -WorkingDirectory $new
    $step = 'set_action_preserving_principal'
    Set-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Principal $task.Principal | Out-Null
    $step = 'enable_task'
    Enable-ScheduledTask -TaskName $name -TaskPath '\' | Out-Null
    $step = 'start_task'
    if ((Get-ScheduledTask -TaskName $name -TaskPath '\').State -ne 'Running') { Start-ScheduledTask -TaskName $name -TaskPath '\' }
    $receipt = @{ status='addon_task_action_updated'; principal_preserved=$true; other_workers_changed=$false; queue_acceptance='pending_actual_completion' }
} catch {
    $receipt = @{ status='addon_task_action_update_failed'; step=$step; error_id=$_.FullyQualifiedErrorId; category=[string]$_.CategoryInfo.Category; hresult=$_.Exception.HResult; message=$_.Exception.Message }
    $receipt | ConvertTo-Json -Compress
    exit 1
}
$receipt | ConvertTo-Json -Compress
