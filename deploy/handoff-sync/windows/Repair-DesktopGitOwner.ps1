$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator operator required.' }
if ($identity.User.Value -ne 'S-1-5-21-1540169956-3528793716-153981418-1001') { throw 'The inspected Tom identity is required.' }
$path = 'G:\OneDrive\MeldTools\.worktrees\alfador-desktop-dispatcher\.git'
$beforeOwner = 'MYTHIC\CodexSandboxOffline'
$afterOwner = 'MYTHIC\Tom'
$item = Get-Item -Force -LiteralPath $path
if ($item.PSIsContainer -or $item.LinkType -or $item.LinkTarget) { throw 'A regular worktree pointer file is required; links are preserved.' }
$acl = Get-Acl -LiteralPath $path
$accessBefore = $acl.GetSecurityDescriptorSddlForm([Security.AccessControl.AccessControlSections]::Access)
$bytesBefore = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
$receiptPath = 'C:\Users\Tom\AppData\Local\QuestLogNativePreparation\20261117-candidate12\desktop\git-owner-repair.json'
if ($acl.Owner -eq $afterOwner) {
    if (-not (Test-Path -LiteralPath $receiptPath)) { throw 'Owner changed without this repair receipt; preserved for reconciliation.' }
    $receipt = Get-Content -Raw -LiteralPath $receiptPath | ConvertFrom-Json
    if ($receipt.path -ne $path -or $receipt.original_owner -ne $beforeOwner -or $receipt.file_sha256 -ne $bytesBefore -or $receipt.access_sddl -ne $accessBefore) { throw 'Previous repair receipt or file/ACL changed; preserved.' }
    @{status='desktop_git_owner_already_repaired';path=$path;acl_rules_changed=$false} | ConvertTo-Json -Compress
    exit 0
}
if ($acl.Owner -ne $beforeOwner) { throw 'Owner differs from inspected evidence; preserved.' }
$rules = @($acl.Access)
if ($rules.Count -ne 7 -or @($rules | Where-Object { -not $_.IsInherited -or [string]$_.AccessControlType -ne 'Allow' }).Count -ne 0) {
    throw 'ACL differs from inspected inherited allow rules; preserved.'
}
$expectedRules = @(
    'S-1-5-21-2185774917-44692342-3051567128-157386155|Modify, Synchronize|Allow|True|None|None',
    'MYTHIC\CodexSandboxUsers|Modify, Synchronize|Allow|True|None|None',
    'S-1-5-21-1734475656-531425964-3370079825-2587781591|Modify, Synchronize|Allow|True|None|None',
    'BUILTIN\Administrators|FullControl|Allow|True|None|None',
    'NT AUTHORITY\SYSTEM|FullControl|Allow|True|None|None',
    'NT AUTHORITY\Authenticated Users|Modify, Synchronize|Allow|True|None|None',
    'BUILTIN\Users|ReadAndExecute, Synchronize|Allow|True|None|None'
) | Sort-Object
$actualRules = @($rules | ForEach-Object {
    '{0}|{1}|{2}|{3}|{4}|{5}' -f $_.IdentityReference, $_.FileSystemRights, $_.AccessControlType, $_.IsInherited, $_.InheritanceFlags, $_.PropagationFlags
}) | Sort-Object
if (($actualRules -join "`n") -cne ($expectedRules -join "`n")) { throw 'Exact inspected ACL rules changed; preserved.' }
$receipt = @{schema='questlog.desktop-git-owner-repair.v1';path=$path;original_owner=$beforeOwner;
    requested_owner=$afterOwner;file_sha256=$bytesBefore;access_sddl=$accessBefore;state='prepared'}
if (Test-Path -LiteralPath $receiptPath) { throw 'An existing partial repair receipt requires reconciliation.' }
$receipt | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
& "$env:SystemRoot\System32\icacls.exe" $path /setowner $afterOwner /L
if ($LASTEXITCODE -ne 0) { throw 'Single-file owner change failed; receipt preserved.' }
$after = Get-Acl -LiteralPath $path
if ($after.Owner -ne $afterOwner -or $after.GetSecurityDescriptorSddlForm([Security.AccessControl.AccessControlSections]::Access) -ne $accessBefore -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $bytesBefore) {
    throw 'Owner repair verification failed; stop and inspect the preserved receipt.'
}
$receipt.state = 'verified_owner_only'
$receipt | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
@{status='desktop_git_owner_repaired';path=$path;owner=$after.Owner;acl_rules_changed=$false;file_bytes_changed=$false} | ConvertTo-Json -Compress
