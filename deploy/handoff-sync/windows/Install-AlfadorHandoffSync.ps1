[CmdletBinding()]
param(
    [string]$Root = "G:\OneDrive\MeldTools\ServerHandoffs",
    [string]$SshConfig = "C:\Users\Tom\.ssh\config"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$source = Join-Path $PSScriptRoot "Sync-AlfadorHandoffs.ps1"
if (-not (Test-Path -LiteralPath $source)) { throw "Missing sync script: $source" }
$launcherSource = Join-Path $PSScriptRoot "Run-AlfadorHandoffSyncHidden.vbs"
if (-not (Test-Path -LiteralPath $launcherSource)) { throw "Missing hidden launcher: $launcherSource" }
New-Item -ItemType Directory -Force -Path $Root | Out-Null
$installed = Join-Path $Root "Sync-AlfadorHandoffs.ps1"
Copy-Item -LiteralPath $source -Destination $installed -Force
$launcher = Join-Path $Root "Run-AlfadorHandoffSyncHidden.vbs"
Copy-Item -LiteralPath $launcherSource -Destination $launcher -Force

$arguments = "`"$launcher`" `"$installed`" `"$Root`" `"$SshConfig`""
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument $arguments
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 2)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -StartWhenAvailable

Register-ScheduledTask -TaskName "Alfador Server Handoff Sync" -Action $action `
    -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installed -Mode Both `
    -Root $Root -SshConfig $SshConfig
if ($LASTEXITCODE -ne 0) { throw "Initial handoff sync failed" }

Write-Host "Installed Alfador handoff sync."
Write-Host "Windows landing folder: $Root"
Write-Host "Task: Alfador Server Handoff Sync (silent, every 2 minutes while this user is logged on)"
