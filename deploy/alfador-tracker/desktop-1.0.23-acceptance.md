# Server A acceptance receipt for Desktop 1.0.23

Checked 2026-11-04. **Read/draft/icon contract confirmed; write activation remains
blocked by undeployed logging configuration.** No production credentials were
issued, no real player builds were mutated, no client policy was changed and
no production service was restarted. Client implementation is reported by the
Desktop handoff, not independently inspected here.

## Results and boundaries

| Check | Result |
| --- | --- |
| Public editor/legacy discovery | HTTP 200, enabled true, no-store |
| Public OpenAPI | HTTP 200; 1.1.0 editor/save/catalog component schemas match source |
| Registered owners | Current exact allowlist `[1]`, enabled true; three existing read scopes only |
| Build-write registration | false; unchanged |
| Unauthenticated editor/catalog | HTTP 401, no-store, no redirects |
| Real MySQL ER concurrent saves | One 200, one 409, exactly original + accepted history revisions |
| Real MySQL ERR concurrent saves | One 200, one 409, exactly original + accepted history revisions |
| Revoke-before-final-commit, both games | 401, build and history rolled back |
| Fixture cleanup | All disposable tables removed; real build/grant/user rows untouched |
| Complete synthetic examples | ER 47 editable fields, ERR 63; all present, schema-validated and site-validator-accepted |
| Anonymous example art | All 21 distinct non-null paths: 200, image/webp, RIFF/WEBP bytes, no redirect; no cookies or credentials sent |
| Private response examples | Not copied from real accounts; synthetic identities cannot select a real resource |
| Real Desktop authenticated happy-path/manual Save | Pending owner activation and end-to-end acceptance; not claimed by fixture tests |
| Effective nginx redaction | NOT attested: inspected nginx.conf still selects raw default access/error files; sanitizer units not installed |

The fresh MySQL verifier used synthetic request headers for version 1.0.23, not
the Desktop binary. It exercises the actual endpoint/authorization/save code on
disposable InnoDB clones. This is not a private HTTPS acceptance claim.

Fresh source receipt: all 69 Tracker tests passed with isolated nginx/socket gates
enabled (no skips), including complete-example schema validation and identical-name
Curio/rune category isolation. Python compilation, diff whitespace and scoped
secret guard passed. No commit/push performed.

## Current public editor manifest

Captured without credentials after the reported reboot:

```json
{
  "schema": "questlog.alfador-tracker.editor-manifest.v1",
  "enabled": true,
  "read_scope": "tracker:builds:read",
  "write_scope": "tracker:builds:write",
  "write_scope_registered": false,
  "editor_url_template": "https://questlog.casual-heroes.com/api/v1/alfador-tracker/me/builds/{id}/editor/",
  "save_url_template": "https://questlog.casual-heroes.com/api/v1/alfador-tracker/me/builds/{id}/save/",
  "catalog_url": "https://questlog.casual-heroes.com/api/v1/alfador-tracker/catalog/",
  "maximum_save_bytes": 65536,
  "requires_new_explicit_consent": true,
  "create_delete_publish_journey_writes": false
}
```

Do not change Desktop's scope gate or infer write authority from enabled=true.
Only fresh explicit consent can issue a new write-bearing grant after registration.
Older read grants, including their refreshes, are not elevated.

## Complete examples to transfer

- `examples/editor-er.json`: ER 1.17.3.
- `examples/editor-err.json`: ERR 2.3.8.1.
- `app/alfador_tracker/openapi.json`: exact 1.1.0 schemas.

These are complete BuildEditor JSON responses with synthetic resource IDs,
timestamps, names and revisions, plus actual public catalog identities/effects.
They are not real saved resources, optimization recommendations or save targets.
All empty slot/option fields remain present as null/empty structures. The raw
build is complete, not a partial patch. The examples contain no owner identifiers,
share/overlay tokens, account payloads, API credentials or real private build data.
The offline `example_contract.example_editor` generator replaces its build loader
only in its own process and never reads a player row or modifies running workers.

Example Curio is intentionally inactive and rune copies are zero: preserve these
values, not truthiness defaults. Class, Fortune, rune/affinity/Enkindling records
may legitimately have no verified art. Keep null as a placeholder, never fabricate
an icon or send credentials to retrieve one. Great Rune is not persisted in the
current saved-build table; the existing warning remains, not an invented field.

## Exact hydration and binding matrix

`items` hydrates selected entries only; it is not a complete picker. `build` is
the full authoritative editable object. Prefer the explicit field; for collection
entries use `(game, item.category, item.selection_value)`. Never resolve by a
bare display name or a numeric ID from another category/game.

| Build value | items.field | Catalog category / identity |
| --- | --- | --- |
| `rh1/rh2/rh3/lh1/lh2/lh3_weapon_id` | Exact slot field | weapons, integer selection_value |
| `helm/chest/gauntlet/leg_id` | Exact armor field | armor, integer regulation selection_value; slot must match |
| `talisman_1_id` through `_4_id` | Exact talisman field | talismans, integer regulation selection_value |
| `class_id` | class_id | classes, integer selection_value |
| `spells[]` | spells | spells, match each integer selection_value in the array |
| `slot_aow_name` | Exact slot AoW field | Native skill is resolution=named with name/icon only; ashes picker supplies selectable replacement metadata |
| `spirit_ash_name` | spirit_ash_name | spirits, exact string selection_value |
| `tear_1_name`, `tear_2_name` | Exact tear field | tears, exact string selection_value |
| `fortune_name`, `minor_fortune_name` | Exact Fortune field | fortunes, exact string selection_value, ERR only |
| `curio_selections` keys | curios | curios; match selection_value to dictionary key; retain effectIndex/active/collapsed |
| `rune_inventory[]` | runeforging | runeforging; match selection_value to entry.name; retain copies and server metadata |
| `slot_affinity` | No separate items row | affinities string selection_value; weapon.details.affinities describes valid paths/max upgrades |
| `slot_enkindle_affix`, `slot_enkindle_rarity` | No separate items row | enkindling picker for affix string; rarity enum is common/rare/legendary/null; server checks exact tuple/compatibility |
| `weapon_upgrade_levels` | No separate items row | Map by exact slot; validate against selected weapon/path |
| Attributes, rune/spirit/Scadutree levels and other scalar options | No separate items row | Bind explicit BuildEditor fields, not inferred item identity |

The `curios` and `runeforging` hydration tags are not literal top-level editable
property names. Their payloads remain `curio_selections` and `rune_inventory`.
A regression includes identical Curio/rune display names and verifies category
isolation. `resolution=unresolved` retains the original saved selection; do not
silently clear it. `resolution=named` is not permission to select a weapon-locked
skill on another weapon. Incompatible saves fail instead of normalizing silently.
New-game Desktop profiles do not extend these ER/ERR-only routes or scopes.

## Credential-free art contract

`icon_url` is null or a same-origin relative path under
`/api/soulslike/site-media/{elden_ring|err}/.../`. No query/fragment/bearer is
needed. Use the exact returned path, including its trailing slash; do not rewrite
it based on a guessed filename extension. The existing public GET handler allowlists the release asset, verifies
path containment, MIME receipt, byte length and SHA256, and serves image/webp
with nosniff, ETag and public immutable caching. It is not a login redirect route.
Private editor/catalog responses remain no-store; public immutable art caching is
intentional and contains no private account data. Respect the existing 600/minute
asset rate limit and cache art rather than refetching on each editor update.

Desktop may keep its strict no-auth/no-cookie/no-redirect, raster-only policy.
If a proxy/CDN returns a challenge, HTML, redirect, SVG or rate limit, show a
placeholder; do not retry with a token, broaden origins or reinterpret the body.
All 21 example URLs passed this strict policy through the live public host.

## Remaining operator sequence

1. Review and install both logging halves using `logging-redaction-operator.md`
   and `error-log-sanitizer.md`. Rebooting QuestLog alone cannot install nginx
   configuration, the isolated receiver package or its systemd units.
2. Owner performs required reload/restart and all-sink sentinel/public smoke
   checks. Confirm effective handler/config coverage and old nginx worker drain.
   Never attest redaction based only on source or service=active.
3. Read current status again. Preserve enabled state and the complete then-current
   owner allowlist. Only after logging acceptance, use the approved configure
   workflow with allow-build-write. No automatic grant upgrade or token rotation.
4. Return the resulting public manifest. Owner signs out, selects Desktop's new
   build-edit sign-in, explicitly checks consent, and verifies the returned scope.
5. Use an appropriate disposable owned build for real private read/catalog/manual
   Save/409/revoke acceptance. No blind retry/merge; preserve dirty state. Site
   visibility and Journey/save locks remain outside this scope.

No Server B/Core changes or Corvus credential reuse are needed. Do not call the
write pilot ready while step 1/2 remain incomplete.
