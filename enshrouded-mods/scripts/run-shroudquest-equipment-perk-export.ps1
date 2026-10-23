[CmdletBinding()]
param(
    [string]$GameDirectory = "E:\SteamLibrary\steamapps\common\Enshrouded",
    [string]$ArchivePath = "D:\Downloads\shroudquest-equipment-perk-exporter-0.11.8.tar.gz",
    [int]$FirstExportNumber = 120
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Assert-Path {
    param([string]$Path, [string]$Description)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "$Description was not found: $Path"
    }
}

$ClientDirectory = Join-Path $GameDirectory "EnshouredeWikiClient"
$EmmPath = Join-Path $ClientDirectory "emm.exe"
$ModsDirectory = Join-Path $GameDirectory "mods"
$ModDirectory = Join-Path $ModsDirectory "shroudquest-wiki-export"
$BackupRoot = Join-Path $ClientDirectory "exporter-backups"
$ManifestPath = Join-Path $ModDirectory "mod.json"
$ScriptPath = Join-Path $ModDirectory "src\mod.lua"

Write-Step "Validating paths"
Assert-Path $GameDirectory "Enshrouded game directory"
Assert-Path $ClientDirectory "EnshouredeWikiClient directory"
Assert-Path $EmmPath "emm.exe"
Assert-Path $ArchivePath "Exporter archive"

Write-Step "Validating the exporter archive"
$KnownHashes = @(
    # Original 0.11.8 package.
    "4cb019ab97ce78c710cffb7d2efe9129f00497aa46fddf4151b56f1853316e56",
    # Same exporter code with corrected installation documentation.
    "07a1bc6c08f6aee03bcb0475acc1d2f069f866d2e6804c3cf5be62b55dfdc648"
)
$ActualHash = (Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host "Archive: $ArchivePath"
Write-Host "SHA-256: $ActualHash"
if ($KnownHashes -notcontains $ActualHash) {
    throw "This is not a recognized ShroudQuest equipment-perk exporter archive."
}

Write-Step "Moving old exporter backups outside the scanned mods directory"
New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
$MisplacedBackups = @(
    Get-ChildItem -LiteralPath $ModsDirectory -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like "shroudquest-wiki-export-backup-*" }
)
foreach ($MisplacedBackup in $MisplacedBackups) {
    $Destination = Join-Path $BackupRoot $MisplacedBackup.Name
    if (Test-Path -LiteralPath $Destination) {
        $Destination = Join-Path $BackupRoot ("{0}-{1}" -f $MisplacedBackup.Name, (Get-Date -Format "yyyyMMdd-HHmmssfff"))
    }
    Move-Item -LiteralPath $MisplacedBackup.FullName -Destination $Destination
    Write-Host "Moved ignored backup out of mods: $Destination"
}

Write-Step "Backing up the currently installed exporter"
if (Test-Path -LiteralPath $ModDirectory) {
    $BackupStamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $BackupDirectory = Join-Path $BackupRoot "shroudquest-wiki-export-backup-$BackupStamp"
    if (Test-Path -LiteralPath $BackupDirectory) {
        $BackupDirectory = Join-Path $BackupRoot "shroudquest-wiki-export-backup-$BackupStamp-$([guid]::NewGuid().ToString('N').Substring(0, 8))"
    }
    Copy-Item -LiteralPath $ModDirectory -Destination $BackupDirectory -Recurse
    Write-Host "Backup created: $BackupDirectory"
} else {
    Write-Host "No existing exporter was found; no backup was needed."
}

Write-Step "Installing exporter 0.11.8 into the game-directory mods folder"
& tar.exe -xzf $ArchivePath -C $GameDirectory
if ($LASTEXITCODE -ne 0) {
    throw "tar.exe failed with exit code $LASTEXITCODE."
}

Assert-Path $ManifestPath "Installed exporter manifest"
Assert-Path $ScriptPath "Installed exporter Lua script"

$Manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
if ($Manifest.name -ne "ShroudQuest Equipment Perk Export") {
    throw "Wrong exporter installed. Found name: $($Manifest.name)"
}
if ($Manifest.version -ne "0.11.8") {
    throw "Wrong exporter installed. Found version: $($Manifest.version)"
}
if (-not (Select-String -LiteralPath $ScriptPath -Pattern "equipment-perk-fields.csv" -SimpleMatch -Quiet)) {
    throw "The installed Lua script does not contain the equipment-perk export marker."
}
Write-Host "Installed: $($Manifest.name) $($Manifest.version)" -ForegroundColor Green
Write-Host "Manifest:  $ManifestPath"

Write-Step "Selecting a new export directory"
$ExportNumber = $FirstExportNumber
do {
    $ExportDirectory = Join-Path $ClientDirectory "export-$ExportNumber"
    $ExportNumber++
} while (Test-Path -LiteralPath $ExportDirectory)
New-Item -ItemType Directory -Path $ExportDirectory | Out-Null
Write-Host "Export directory: $ExportDirectory"

Write-Step "Running the bounded equipment-perk export"
Push-Location $GameDirectory
try {
    $EmmOutput = @(& $EmmPath run `
        --export `
        --force `
        --game-directory $GameDirectory `
        --export-directory $ExportDirectory 2>&1)
    $EmmExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
$EmmOutput | ForEach-Object { Write-Host $_ }
$EmmText = $EmmOutput -join [Environment]::NewLine
if ($EmmExitCode -ne 0 -or $EmmText -match "Errors loading some mods|Duplicate mod ID") {
    throw "EML export failed with exit code $EmmExitCode."
}

Write-Step "Verifying exported equipment metadata"
$ResultDirectory = Join-Path $ExportDirectory "shroudquest-wiki"
$SummaryPath = Join-Path $ResultDirectory "summary.txt"
$FieldsPath = Join-Path $ResultDirectory "equipment-perk-fields.csv"
$ValuesPath = Join-Path $ResultDirectory "equipment-perk-values.csv"

Assert-Path $ResultDirectory "Export result directory"
Assert-Path $SummaryPath "Export summary"
Assert-Path $FieldsPath "Equipment perk field inventory"
Assert-Path $ValuesPath "Equipment perk values"

$Summary = Get-Content -LiteralPath $SummaryPath -Raw
Write-Host $Summary
if ($Summary -notmatch "mode=equipment_perk_metadata") {
    throw "The wrong exporter ran. The summary does not contain mode=equipment_perk_metadata."
}

$FieldRows = @(Import-Csv -LiteralPath $FieldsPath)
$ValueRows = @(Import-Csv -LiteralPath $ValuesPath)
Write-Host "Relevant type fields:    $($FieldRows.Count)"
Write-Host "Equipment field values: $($ValueRows.Count)"

Write-Step "Packaging the verified result"
$ResultArchive = "$ExportDirectory.zip"
Compress-Archive -LiteralPath $ResultDirectory -DestinationPath $ResultArchive

Write-Host ""
Write-Host "SUCCESS" -ForegroundColor Green
Write-Host "Result folder:  $ResultDirectory"
Write-Host "Result archive: $ResultArchive"
Write-Host "Send the result archive back for catalog installation."
