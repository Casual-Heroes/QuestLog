[CmdletBinding()]
param(
    [ValidateSet("Pull", "Push", "Both", "Receipts")]
    [string]$Mode = "Both",
    [string]$Root = "G:\OneDrive\MeldTools\ServerHandoffs",
    [string]$SshConfig = "C:\Users\Tom\.ssh\config"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$DecisionStart = 1795375763

$Servers = @(
    @{ Name = "Server-A"; Alias = "chcmty"; Root = "/home/fulldata/ServerHandoffs" },
    @{ Name = "Server-B"; Alias = "alfador"; Root = "/home/ryven/ServerHandoffs" }
)

function Assert-ExternalSuccess([string]$Label) {
    if ($LASTEXITCODE -ne 0) { throw "$Label failed with exit code $LASTEXITCODE" }
}

function Assert-SafeName([string]$Name) {
    if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$') {
        throw "Unsafe handoff filename: $Name"
    }
}

function Get-RemoteHash([hashtable]$Server, [string]$RemotePath) {
    $line = & ssh -F $SshConfig $Server.Alias "sha256sum -- '$RemotePath'" 2>$null
    Assert-ExternalSuccess "remote checksum $($Server.Name)"
    if ($line -notmatch '^([a-f0-9]{64})\s') { throw "Invalid remote checksum response" }
    return $Matches[1]
}

function Pull-Server([hashtable]$Server, [switch]$DecisionsOnly, [string]$ExchangeRoot = $Root) {
    $destination = Join-Path $ExchangeRoot ("From-" + $Server.Name)
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    $remoteOutbox = $Server.Root + "/outbox"
    $selection = ''
    if ($DecisionsOnly) {
        $selection = " -name 'QUESTLOG-DECISION-*.json' -size -12001c -newermt @$(($DecisionStart - 1))"
    }
    $names = & ssh -F $SshConfig $Server.Alias "mkdir -p '$remoteOutbox'; find '$remoteOutbox' -maxdepth 1 -type f$selection -printf '%f\n'"
    Assert-ExternalSuccess "list $($Server.Name) outbox"
    $names |
        ForEach-Object {
            if ($null -eq $_) { return }
            $name = $_.Trim()
            if (-not $name) { return }
            Assert-SafeName $name
            $remotePath = "$remoteOutbox/$name"
            $remoteHash = Get-RemoteHash $Server $remotePath
            $localPath = Join-Path $destination $name
            if (Test-Path -LiteralPath $localPath) {
                $localHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $localPath).Hash.ToLowerInvariant()
                if ($localHash -ne $remoteHash) { throw "Immutable collision: $localPath" }
            } else {
                $temporary = "$localPath.partial"
                if ($DecisionsOnly) { $temporary += '-decision' }
                Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
                try {
                    & scp -F $SshConfig "$($Server.Alias):$remotePath" $temporary
                    Assert-ExternalSuccess "pull $($Server.Name)/$name"
                    $downloadedHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $temporary).Hash.ToLowerInvariant()
                    if ($downloadedHash -ne $remoteHash) { throw "Downloaded checksum mismatch: $name" }
                    Move-Item -LiteralPath $temporary -Destination $localPath
                    Write-Host "Pulled $($Server.Name)/$name"
                } finally {
                    Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
                }
            }
        }
}

function Push-Server([hashtable]$Server, [switch]$ReceiptsOnly, [string]$ExchangeRoot = $Root) {
    $base = Join-Path $ExchangeRoot ("To-" + $Server.Name)
    $pending = Join-Path $base "Pending"
    $sent = Join-Path $base "Sent"
    New-Item -ItemType Directory -Force -Path $pending, $sent | Out-Null
    $remoteInbox = $Server.Root + "/inbox"
    & ssh -F $SshConfig $Server.Alias "mkdir -p '$remoteInbox'"
    Assert-ExternalSuccess "create $($Server.Name) inbox"
    $filter = '*'
    if ($ReceiptsOnly) { $filter = 'QUESTLOG-RESPONSE-*-desktop-1.json' }
    Get-ChildItem -LiteralPath $pending -Filter $filter -File | ForEach-Object {
        Assert-SafeName $_.Name
        $localHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()
        $remotePath = "$remoteInbox/$($_.Name)"
        $remoteExists = & ssh -F $SshConfig $Server.Alias "test -f '$remotePath'"
        if ($LASTEXITCODE -eq 0) {
            $remoteHash = Get-RemoteHash $Server $remotePath
            if ($remoteHash -ne $localHash) { throw "Immutable remote collision: $remotePath" }
        } else {
            $temporary = "$remotePath.partial-$([guid]::NewGuid().ToString('N'))"
            & scp -F $SshConfig $_.FullName "$($Server.Alias):$temporary"
            Assert-ExternalSuccess "push $($Server.Name)/$($_.Name)"
            $uploadedHash = Get-RemoteHash $Server $temporary
            if ($uploadedHash -ne $localHash) {
                & ssh -F $SshConfig $Server.Alias "rm -f '$temporary'"
                throw "Uploaded checksum mismatch: $($_.Name)"
            }
            & ssh -F $SshConfig $Server.Alias "test ! -e '$remotePath' && mv '$temporary' '$remotePath'"
            Assert-ExternalSuccess "activate $($Server.Name)/$($_.Name)"
        }
        $sentPath = Join-Path $sent $_.Name
        if (Test-Path -LiteralPath $sentPath) {
            $sentHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $sentPath).Hash.ToLowerInvariant()
            if ($sentHash -ne $localHash) { throw "Immutable sent collision: $sentPath" }
            Remove-Item -LiteralPath $_.FullName
        } else {
            Move-Item -LiteralPath $_.FullName -Destination $sentPath
        }
        Write-Host "Pushed $($Server.Name)/$($_.Name)"
    }
}

New-Item -ItemType Directory -Force -Path $Root | Out-Null
if (-not (Test-Path -LiteralPath $SshConfig)) { throw "SSH config not found: $SshConfig" }

if ($Mode -in @('Both', 'Receipts')) {
    $receiver = Join-Path $PSScriptRoot 'Receive-QuestLogDecisions.Bridge01.ps1'
    $mutex = [Threading.Mutex]::new($false, 'Local\QuestLogDesktopDecisionReceipts')
    $locked = $false
    try {
        try { $locked = $mutex.WaitOne([TimeSpan]::FromSeconds(30)) }
        catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw 'A Desktop receipt pass is already running.' }
        if (-not (Test-Path -LiteralPath $receiver -PathType Leaf)) { throw 'Desktop receipt helper is missing.' }
        $localAppData = [Environment]::GetFolderPath('LocalApplicationData')
        if (-not $localAppData) { throw 'Local AppData is unavailable.' }
        $receiptRoot = Join-Path $localAppData 'QuestLogDesktopReceipts'
        $subdirectories = @('From-Server-B', 'To-Server-B', 'To-Server-B\Pending', 'To-Server-B\Sent', '.decision-state', '.decision-state\desktop')
        $directories = @($receiptRoot) + @($subdirectories | ForEach-Object { Join-Path $receiptRoot $_ })
        foreach ($directory in $directories) {
            if (-not (Test-Path -LiteralPath $directory)) {
                New-Item -ItemType Directory -Path $directory | Out-Null
            }
            $item = Get-Item -LiteralPath $directory
            if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Invalid local receipt directory: $directory"
            }
        }
        $core = $Servers[1]
        Pull-Server $core -DecisionsOnly -ExchangeRoot $receiptRoot
        $report = & $receiver -Recipient desktop -Root $receiptRoot -NotBefore $DecisionStart
        Write-Host "Desktop decision receipts: $report"
        Push-Server $core -ReceiptsOnly -ExchangeRoot $receiptRoot
    } catch {
        if ($Mode -eq 'Receipts') { throw }
        Write-Warning "Desktop receipt pass failed: $($_.Exception.Message)"
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

foreach ($server in $Servers) {
    if ($Mode -in @("Pull", "Both")) { Pull-Server $server }
    if ($Mode -in @("Push", "Both")) { Push-Server $server }
}
