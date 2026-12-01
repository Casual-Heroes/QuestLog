# Crimson Desert acquisition additions r1

2026-11-04. Additive review for patch2.04.04 / build1.0.0.3479 / base revisionr11.

Input: `crimson-desert-3479-acquisition-additions-review-r1.zip` in the supplied
Crimson Desert mod storage directory.

Computed and code-pinned ZIP SHA256:
`15f155d0bbb5a0642141eeb30f59a76b9bb652a1ba9bf45d1f8b491c3f0f4f42`.
No separate publisher checksum sidecar was supplied for this additive package.
Every one of its12 manifest artifacts passed bytes/SHA256/JSONL count checks.
The baseline manifest digest and every declared input digest match sealed R11.
This establishes identity/integrity relative to the reviewed supplied archive,
not external publisher authentication or independent runtime pickup observations.

## Staging

All13 original files, including large administrative evidence and the supplied
reference scripts, remain separately staged at:

`/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11-acquisition-r1`.

No supplied Python script was executed or imported. The original R11 directory
and manifest are unchanged. The generated12MB player-only acquisition projection
is checksum-bound by `installation.json`; requests never parse the319MB evidence
feed. New projection data stays on game storage, outside Git and the root disk.

The reviewed repository installer reproduces staging only into a new directory:

```bash
chwebsiteprj/bin/python manage.py install_crimson_desert_acquisition /mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-acquisition-additions-review-r1.zip
```

It rejects wrong archive/baseline/input hashes, path traversal, duplicate archive
members, symlinks, oversized archives, changed equipment identities, changed
non-acquisition fields and removed original guidance. It refuses overwrite.
No SQL or credentials change. No service restart occurs in the installer.

## Player/API changes

- Existing1,661 equipment entries preserved; 510 gain guidance/routes, bringing
  coverage to1,346.315 remain unresolved, not declared unobtainable.
-761 initial-crafting entries; original enhancement recipes remain separate.
-1,047 currently visible other items enriched by exact package identity; no
  source/archive item is made public merely because it has acquisition evidence.
-All1,891 equipment exclusions remain unavailable. Visione retains one family
  entry and its original memory aliases. Unknown stats remain unknown.
-Details show named materials, ingredient groups, Knowledge/books and container
  shops. Catalog cards show short guidance. Internal shop symbols are displayed
  as unavailable names rather than guessed translations/locations.
-API records carry acquisition revision/routes/crafting and resolved related
  links. The manifest advertises `acquisition_additions`; clients must refresh
  discovery and include that revision in cache invalidation.
-Notes are escaped literal content; raw evidence/candidates/provenance are not
  agent instructions, public narrative, confirmed pickups or calculated chances.

## Activation and rollback

Operator restart is required to discard process-local catalogs/templates:

```bash
sudo systemctl restart casualheroes
```

No new static assets were added; R11 collected icons are unchanged. After restart
check Scarecrow Cloak1000335, White Horn's Ring8501, the Knowledge/book/container
chain for Finely Crafted Gold Ring620011, Visione14510 and excluded Kark2111117.
Verify authenticated non-admin item/domain analysis includes acquisition-r1 and
raw archives still require admin. Runtime pickup/availability is not asserted.

Rollback must deselect this overlay/adapter under operator control and restart;
keep sealed R11 and overlay evidence. Do not overwrite the baseline, reset the
shared worktree, or remove unrelated player-entity/Tracker/ERR work.

Live authenticated verification and operator restart remain pending. No commit
or push is included in this data-integration task.

Validation:220 combined Crimson Desert, Corvus, Tracker, QuestLink, desktop-route
and ER/ERR regression tests passed with an isolated test cache. Coverage includes
all1,891 excluded identities, all1,661 equipment identities, retained display
fields/guidance, separate initial/refinement recipes, blueprint/container/shop
text, safe HTML escaping, exact-package joining, read-only API contracts and
preserved unknown fees/chances. Local cold manifest generation measured1.155s;
this is not a production load test. Python compilation and diff-whitespace checks
also passed. The existing admin_tools template-loader warning remains unchanged.
