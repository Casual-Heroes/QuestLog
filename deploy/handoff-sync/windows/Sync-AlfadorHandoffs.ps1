[CmdletBinding()]
param(
    [ValidateSet("Pull", "Push", "Both")]
    [string]$Mode = "Both",
    [string]$Root = "G:\OneDrive\MeldTools\ServerHandoffs",
    [string]$SshConfig = "C:\Users\Tom\.ssh\config"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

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

function Pull-Server([hashtable]$Server) {
    $destination = Join-Path $Root ("From-" + $Server.Name)
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    $remoteOutbox = $Server.Root + "/outbox"
    & ssh -F $SshConfig $Server.Alias "mkdir -p '$remoteOutbox'; find '$remoteOutbox' -maxdepth 1 -type f -printf '%f\n'" |
        ForEach-Object {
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
                Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
                & scp -F $SshConfig "$($Server.Alias):$remotePath" $temporary
                Assert-ExternalSuccess "pull $($Server.Name)/$name"
                $downloadedHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $temporary).Hash.ToLowerInvariant()
                if ($downloadedHash -ne $remoteHash) {
                    Remove-Item -LiteralPath $temporary -Force
                    throw "Downloaded checksum mismatch: $name"
                }
                Move-Item -LiteralPath $temporary -Destination $localPath
                Write-Host "Pulled $($Server.Name)/$name"
            }
        }
    Assert-ExternalSuccess "list $($Server.Name) outbox"
}

function Push-Server([hashtable]$Server) {
    $base = Join-Path $Root ("To-" + $Server.Name)
    $pending = Join-Path $base "Pending"
    $sent = Join-Path $base "Sent"
    New-Item -ItemType Directory -Force -Path $pending, $sent | Out-Null
    $remoteInbox = $Server.Root + "/inbox"
    & ssh -F $SshConfig $Server.Alias "mkdir -p '$remoteInbox'"
    Assert-ExternalSuccess "create $($Server.Name) inbox"
    Get-ChildItem -LiteralPath $pending -File | ForEach-Object {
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

foreach ($server in $Servers) {
    if ($Mode -in @("Pull", "Both")) { Pull-Server $server }
    if ($Mode -in @("Push", "Both")) { Push-Server $server }
}
