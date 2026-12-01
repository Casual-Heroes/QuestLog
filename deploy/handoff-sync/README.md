# Alfador shared handoff transport

## Repository version status — November 18, 2026

This folder retains the transport source and dated bootstrap/review procedures
needed to reproduce earlier handoffs. The numbered `WINDOWS-BOOTSTRAP` files,
candidate-specific scripts, and dated review-pilot instructions are historical
operator procedures, not a current activation plan. Use fresh device evidence
and the exact approved runtime packet before choosing a procedure.

See [the source reconciliation record](../REPOSITORY-STATE-20261118.md) for
current Admin asset entry points and the distinction between source, historical
receipts, installed runtime state, and approval to execute.

This transport removes the owner from routine file shuttling between Server A,
Server B/FOMO, and the Windows Desktop development workspace.

## Fixed locations

- Windows/OneDrive: `G:\OneDrive\MeldTools\ServerHandoffs`
- Server A: `/home/fulldata/ServerHandoffs`
- Server B/FOMO: `/home/ryven/ServerHandoffs`
- Existing Windows SSH config: `C:\Users\Tom\.ssh\config`
- Existing aliases: `chcmty` for Server A and `alfador` for Server B

No new SSH keys, tokens, rclone accounts, or shared credentials are introduced.

## Folder routing

The Windows sync creates:

```text
From-Server-A/       immutable files pulled from Server A outbox
From-Server-B/       immutable files pulled from Server B/FOMO outbox
To-Server-A/Pending/ files Windows/Desktop wants delivered to Server A
To-Server-A/Sent/    checksum-verified deliveries
To-Server-B/Pending/ files Windows/Desktop wants delivered to Server B/FOMO
To-Server-B/Sent/    checksum-verified deliveries
```

Linux receives Windows files in its `inbox/` and publishes through `outbox/`.
Transfers are atomic, checksum verified, collision refusing, and non-deleting.

## One-time Windows installation

Copy this `windows` folder to the Windows machine, open ordinary PowerShell as
the owner account, and run:

```powershell
Set-Location G:\OneDrive\MeldTools\ServerHandoffs\handoff-sync\windows
.\Install-AlfadorHandoffSync.ps1
```

The task runs silently every two minutes while the owner is logged on, so the
mapped `G:` drive and OneDrive client are available. It uses the console-free
Windows Script Host launcher and immediately performs the first sync.

## Publishing from Server A or Server B/FOMO

Use the same publisher. Server A defaults to its exchange root:

```bash
python3 scripts/publish_alfador_handoff.py \
  --team ffxiv \
  --recipient desktop \
  --recipient server-b \
  candidate.zip
```

Server B/FOMO supplies its root:

```bash
python3 publish_alfador_handoff.py \
  --exchange-root /home/ryven/ServerHandoffs \
  --team fomo \
  --recipient desktop \
  --recipient server-a \
  candidate.zip
```

Only immutable artifact files are accepted. Secret-like filenames and unsupported
suffixes are refused. Existing different content is never overwritten.

## Boundaries

File arrival is not review, installation, promotion, consent, activation, service
restart, or live acceptance. Each packet must still contain its own manifest,
states, tests, limitations, recipient, and next action. Never place `.env`, keys,
tokens, credentials, databases, account exports, private logs, or raw captures in
the exchange.
