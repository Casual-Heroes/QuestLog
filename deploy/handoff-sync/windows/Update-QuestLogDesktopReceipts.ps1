[CmdletBinding()]
param(
    [string]$Root = 'G:\OneDrive\MeldTools\ServerHandoffs',
    [switch]$RunReceiptCheck
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$task = Get-ScheduledTask -TaskPath '\' -TaskName 'Alfador Server Handoff Sync'
$action = @($task.Actions)
$installed = Join-Path $Root 'Sync-AlfadorHandoffs.ps1'
if ($action.Count -ne 1 -or $action[0].Arguments -notlike "*`"$installed`"*" -or $task.State -eq 'Disabled') {
    throw 'The existing enabled handoff task does not point to the expected script.'
}

$baseline = Join-Path $PSScriptRoot 'Sync-AlfadorHandoffs.before.ps1'
$updated = Join-Path $PSScriptRoot 'Sync-AlfadorHandoffs.ps1'
$helperName = 'Receive-QuestLogDecisions.Bridge01.ps1'
$helper = Join-Path $PSScriptRoot $helperName
$installedHelper = Join-Path $Root $helperName

foreach ($path in @($updated, $helper)) {
    $tokens = $null
    $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw "Invalid PowerShell in $path" }
}

function Read-Normalized([string]$Path) {
    return [IO.File]::ReadAllText($Path).Replace("`r`n", "`n")
}

$current = Read-Normalized $installed
$next = Read-Normalized $updated
if ($current -cne $next -and $current -cne (Read-Normalized $baseline)) {
    throw 'The installed sync script differs from the reviewed baseline.'
}

if (Test-Path -LiteralPath $installedHelper) {
    if ((Get-FileHash -LiteralPath $installedHelper).Hash -cne (Get-FileHash -LiteralPath $helper).Hash) {
        throw 'An unexpected receipt helper already exists.'
    }
} else {
    [IO.File]::Copy($helper, $installedHelper, $false)
}

$backup = $null
if ($current -cne $next) {
    $suffix = [guid]::NewGuid().ToString('N')
    $temporary = "$installed.$suffix.tmp"
    $backup = "$installed.$suffix.bak"
    [IO.File]::Copy($updated, $temporary, $false)
    if ((Read-Normalized $installed) -cne $current) { throw 'The sync script changed during preparation.' }
    [IO.File]::Replace($temporary, $installed, $backup)
}

@{status='desktop_receipt_hook_installed'; task=$task.TaskName; sync_backup=$backup} | ConvertTo-Json -Compress
if ($RunReceiptCheck) { & $installed -Mode Receipts -Root $Root }
