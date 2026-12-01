[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('desktop','addon')][string]$Recipient,
    [string]$Root = 'G:\OneDrive\MeldTools\ServerHandoffs',
    [long]$NotBefore = 0
)
# Metadata receipt only. Never evaluates Instructions, ApprovedPlan or commands.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$inbox = Join-Path $Root 'From-Server-B'
$pending = Join-Path $Root 'To-Server-B\Pending'
$stateRoot = Join-Path $Root ('.decision-state\' + $Recipient)
if (-not (Test-Path -LiteralPath $inbox -PathType Container)) { throw 'Existing handoff inbox required' }
New-Item -ItemType Directory -Force -Path $pending,$stateRoot | Out-Null
foreach ($directory in @($inbox,$pending,$stateRoot)) {
    if ((Get-Item -LiteralPath $directory).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse-point directory refused' }
}
$captured = 0
$rejected = 0
foreach ($file in @(Get-ChildItem -LiteralPath $inbox -Filter 'QUESTLOG-DECISION-*.json' -File | Sort-Object Name | Select-Object -First 5000)) {
    if ($captured -ge 200) { break }
    try {
        if ($file.Length -gt 12000 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Invalid decision file' }
        $value = Get-Content -LiteralPath $file.FullName -Raw | ConvertFrom-Json
        if ($value.schema -ne 'questlog.handoff-decision.v1' -or $value.execution_authorized -ne $false -or $value.live_approval_revalidation_required -ne $true) { throw 'Invalid decision boundary' }
        if (@($value.recipients) -notcontains $Recipient) { continue }
        if ($NotBefore -gt 0 -and [long]$value.decided_at -lt $NotBefore) { continue }
        $decisionId = [guid]::ParseExact($value.decision_id,'D').ToString('D')
        $reviewId = [guid]::ParseExact($value.review_id,'D').ToString('D')
        if ($decisionId -cne $value.decision_id -or $reviewId -cne $value.review_id -or $value.artifact_sha256 -cnotmatch '^[a-f0-9]{64}$') { throw 'Invalid identity' }
        if ($file.Name -cne ('QUESTLOG-DECISION-' + $decisionId + '.json')) { throw 'Invalid decision filename' }
        $decisionHash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $marker = Join-Path $stateRoot ($file.Name + '.received')
        if (Test-Path -LiteralPath $marker) {
            if ((Get-Item -LiteralPath $marker).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Invalid marker' }
            if ([IO.File]::ReadAllText($marker) -cne $decisionHash) { throw 'Changed immutable decision' }
            continue
        }
        $reply = [ordered]@{
            schema = 'questlog.handoff-team-response.v1'; decision_id = $decisionId; decision_sha256 = $decisionHash
            review_id = $reviewId; review_revision = [long]$value.review_revision; artifact_sha256 = $value.artifact_sha256
            recipient = $Recipient; sequence = 1; status = 'received'
            summary = 'Local team receiver captured the owner decision. No work, installation or restart has been executed.'
            result_artifacts = @()
        }
        $raw = ($reply | ConvertTo-Json -Depth 8 -Compress) + "`n"
        $destination = Join-Path $pending ('QUESTLOG-RESPONSE-' + $decisionId + '-' + $Recipient + '-1.json')
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes($raw)
        if (Test-Path -LiteralPath $destination) {
            if ((Get-Item -LiteralPath $destination).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Invalid response target' }
            if ([IO.File]::ReadAllText($destination) -cne $raw) { throw 'Immutable response collision' }
        } else {
            $stream = [IO.File]::Open($destination,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
            try { $stream.Write($bytes,0,$bytes.Length); $stream.Flush() } finally { $stream.Dispose() }
        }
        $stream = [IO.File]::Open($marker,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $bytes=[Text.Encoding]::ASCII.GetBytes($decisionHash);$stream.Write($bytes,0,$bytes.Length) } finally { $stream.Dispose() }
        $captured++
    } catch { $rejected++ }
}
@{received=$captured;rejected=$rejected;execution_performed=$false} | ConvertTo-Json -Compress
