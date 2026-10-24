# QuestLog private-device and unlisted build sharing

## Product contract

QuestLog build planners can be used without an account. A guest can create, calculate, save, restore, export, import, and share a build without writing that build to QuestLog's application database.

There are three deliberately separate states:

1. **Private on this device**: stored in the browser. It is not visible to QuestLog, search engines, community search, or other devices.
2. **Unlisted read-only link**: the build snapshot is encoded after the URL `#` fragment. Anyone given the complete link can view and copy it, but it is not published or discoverable on QuestLog.
3. **QuestLog build**: stored under an authenticated account. Only an account owner may make it discoverable, comment, vote, post, join LFG, or perform another social action.

An optional creator name on an unlisted link is display text, not a verified identity. QuestLog does not add a warning label to the viewing banner; the unlisted nature of the link is explained where the link is created.

## Supported games

| Game | Key | Private vault | Backup/restore | Unlisted view/copy | Data version |
|---|---|---:|---:|---:|---|
| Elden Ring | `elden_ring` | Yes | Yes | Yes | selected regulation release |
| Elden Ring Reforged | `err` | Yes | Yes | Yes | selected regulation release |
| No Rest for the Wicked | `nrftw` | Yes | Yes | Yes | loaded catalog release |
| Remnant II | `remnant_2` | Yes | Yes | Yes | R2 systems build ID |
| Mortal Shell II | `mortal_shell_2` | Yes | Yes | Yes | Steam build `25478144` |
| Crimson Desert | `crimson_desert` | autosaved draft | browser draft only | Yes | verified catalog build |

Crimson Desert currently has one autosaved local draft rather than the multi-build vault. Its unlisted copy returns to that same private draft. This is a known product boundary, not server persistence.

## Customer workflows

### Save privately

Use **Save on This Device**. Vault-backed games allow up to 20 builds per game. Saving never sets `is_public`, never reuses a server build ID, and never overwrites an account build.

### Protect builds from browser cleanup

Use **Download backup**. The filename includes the game key, for example `questlog-ERR-private-builds-2026-09-14.json`. **Restore** accepts only the QuestLog export schema and ignores invalid, oversized, unsupported, or over-limit records.

Browser storage is tied to the browser profile and origin. Clearing site data, private/incognito browsing, browser eviction, switching browsers, or switching devices can remove or hide it. Mobile browsers support the feature, but are more likely to evict local data; backups are strongly recommended.

### Share without publishing

Enter an optional creator name and select **Create share link**. The recipient sees a read-only snapshot and can use **Copy to this device**. Copying creates a new private local record; it does not edit the sender's build and does not publish anything.

The full fragment must be preserved. Chat clients or link shorteners that remove text after `#` will break the snapshot.

### Move into an account

Newly registered users may have supported device-local builds imported privately. Existing accounts do not automatically ingest device-local builds. A local build is never silently merged with or substituted for an existing account build. Publishing remains an explicit authenticated action.

## Architecture

- `device_build_vault.js` owns bounded browser persistence, game-scoped listing, backup, and restore.
- `device_build_share.js` owns validation, sanitization, game/path binding, UTF-8 base64url encoding, and fragment decoding.
- `device_build_import.js` owns the explicitly supported new-account private import flow.
- `partials/unlisted_build_share.html` is the shared creation interface.
- Each builder creates and restores its own compact snapshot because each game's schema differs.

The unlisted envelope is `questlog.unlisted-build.v1` and contains `game`, `data_version`, optional `creator`, and a sanitized `build`. Encoded payloads are limited to 12,000 characters. Nested values, arrays, object keys, text length, numeric validity, and prototype-pollution keys are bounded or rejected.

URL fragments are not included in normal HTTP requests. QuestLog, Nginx, and Cloudflare therefore do not receive the encoded snapshot during ordinary navigation. Browser extensions, screenshots, copied messages, client-side analytics that read `location.hash`, and anyone holding the link can still see it. Unlisted links cannot be revoked.

## Security and privacy boundaries

- No anonymous public publishing or community indexing.
- No anonymous comments, votes, posts, follows, or LFG creation.
- Shared snapshots open read-only and must be copied before editing.
- The requested game must match the encoded game.
- `__proto__`, `prototype`, and `constructor` keys are discarded.
- `is_public` is forced false in all local records and shared snapshots.
- No network call is made by the share codec.
- Do not place secrets, email addresses, access tokens, or sensitive personal information in build names or descriptions.

## Validation and release procedure

Run from the repository root:

```bash
node --check app/questlog_web/static/questlog_web/device_build_share.js
node --check app/questlog_web/static/questlog_web/device_build_vault.js
python manage.py test app.test_soulslike_builder_persistence app.test_member_home app.test_mortal_shell_2_matchup --keepdb
python manage.py check
git diff --check
```

Then test each game in a clean browser profile:

1. Create a recognizable build and optional creator name.
2. Save, reload, export, delete, and restore it.
3. Create a share link and open it in a second private window.
4. Confirm the game, name, creator, equipment, stats, and data version.
5. Confirm the snapshot cannot be edited before copying.
6. Copy it, remove the fragment from the URL, reload, and confirm the private copy remains.
7. Change the `game` query parameter and confirm the link is rejected.
8. Confirm the build is absent from public build search.

After approval, collect static files, deploy the exact reviewed commit, restart the target service, and repeat smoke tests through the public hostname. Keep staging and production databases, environment files, static roots, sockets, and service units isolated.

## Troubleshooting and support

### “Private device storage is unavailable”

Confirm the page is not in a storage-blocked private mode, site storage is allowed, JavaScript is enabled, and the current hostname matches the hostname used when saving. Check browser developer tools for quota or security exceptions. Ask the customer for their downloaded backup; never ask them to paste a private build link into a public ticket.

### Build disappeared

Check browser, browser profile, device, hostname, and whether site data was cleared. Restore the game-keyed JSON backup if available. Device-local data cannot be recovered from QuestLog servers because it was never sent there.

### Share link opens a blank/default build

Confirm the copied URL still contains `#local-build=` and was not truncated. Confirm its `game` query matches the snapshot. Try direct browser paste rather than a service that rewrites links.

### Creator name is missing

The name must be entered before generating the link. Editing the field invalidates the old result; create and copy a new link.

### Wrong or incomplete equipment

Record the game key, displayed data version, browser, and the smallest reproducible build. Check the browser console and verify the recipient's catalog loaded. Never “fix” a version mismatch by silently mapping equipment from a different release.

### Backup will not restore

Verify the file is valid JSON, under 5 MB, uses `questlog.device-build-export.v1`, contains supported game records, and does not exceed 20 builds for that game. Preserve the original file before troubleshooting.

## Support data to request

Request: page URL without the `#local-build` fragment, game, visible data version, browser/OS, exact action, exact error, console error, and whether the issue reproduces in a clean profile. Treat complete share links and backup files as customer-private attachments.

## Known follow-up work

- Give Crimson Desert the same multi-build vault and downloadable backup controls as the other games.
- Add browser-level automated tests for dynamic equipment hydration and read-only controls.
- Add an explicit authenticated “Save this copied build to my QuestLog” action without automatic merging.
- Version migration must be game-specific and must never silently reinterpret removed or renamed items.
