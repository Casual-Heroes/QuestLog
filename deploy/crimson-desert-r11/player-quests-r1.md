# Crimson Desert reviewed player quests r1

2026-11-04. Build1.0.0.3479, additive to sealed R11 and acquisition-r1.

Archive: `/mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-quests-review-r1.zip`.
Computed, reviewed and code-pinned SHA256:
`fc746f2e88c6922ba0b11c96a2cb6e472a62cba9dc938a38885fa6cfbeabcc99`.
No independent publisher checksum sidecar was supplied.

All9 manifest artifacts verified for bytes/SHA256/JSONL counts; all declared
input hashes match sealed R11. All10 original archive files are separately
preserved under:
`/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11-player-quests-r1`.
No archive Python code was executed/imported. Review/disposition/reward evidence
stays administrative, not public page prose or model instructions.

## Data and presentation

-92 reviewed quest lines,1,151 objectives;75 quests contain authored rewards.
-96 activity collections,1,464 objectives, in a separate tab/route.
-All1,296 source quest definitions remain in the original sealed archive and
  review dispositions. The previous896 broad source-derived public entries are
  replaced with reviewed classifications, not deleted from the source archive.
-Cards show title, group and objective count. Details show optional flags,
  parent/branch links, objective descriptions and named rewards per objective.
-No cross-branch totals, guaranteed final rewards, fake start/giver/walkthrough,
  inferred player progress or blanket DLC-only claim. Explicit base-objective
  membership in DLC-authored quest versions is preserved, not guessed.
-Quest/activities public IDs and full hierarchy breadcrumbs remain stable.
-Shared entity relationships resolve to reviewed quest/activity targets only;
  removed source-only quest URLs do not fall back into source records.
-Alfador manifest, domains, generic search/details use the same feeds. Its
  `player_quests` revision is `player-quests-r1`. Generic record serialization
  retains the full graph, including the160-objective activity, without silently
  truncating to100. Scope/ownership policies are unchanged.
-Acquisition-r1 equipment/stat/identity/exclusion behavior remains unchanged.

## Reproduction and activation

From `/srv/ch-webserver`, stage first, then rebuild shared related-entry links:

```bash
chwebsiteprj/bin/python manage.py install_crimson_desert_quests /mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-quests-review-r1.zip
chwebsiteprj/bin/python manage.py build_crimson_desert_player_entities
```

The installer refuses overwrites, mismatched archive/baseline/input hashes,
unsafe/duplicate paths, symlinks, excessive expansion, duplicate objectives,
unresolved branches and cyclic parent hierarchies. The player projection accepts
only the reviewed public schema and preserves nulls. No SQL/credential writes.

The shared projection is regenerated atomically in ignored runtime storage;
the sealed release and acquisition overlay are untouched. No new static asset
is introduced; collectstatic is unnecessary for this template-only UI change.

Operator activation:

```bash
sudo systemctl restart casualheroes
```

After restart verify `/soulslike/database/crimson-desert/quests/`, the separate
`activities/` catalog, and `quests/10011000/` (Hernand in Chaos, Golden Greed,
35 objectives). Check optional markers, internal branch links, reward names,
breadcrumb backtracking, base/DLC filtering, and authenticated Alfador counts
92/96. Private responses stay uncached; raw sources still require admin.

Source installation and local tests are not live authenticated verification.
No service restart, commit or push is performed here. Rollback must restore the
prior quest selection/related-link projection together under operator control;
never overwrite R11, reset the shared worktree or alter acquisition data.

Validation:230 combined Crimson Desert/Corvus/Tracker/QuestLink/ER/ERR regression
tests passed using an isolated in-memory test cache. All188 reviewed quest and
activity detail templates rendered200 locally. Tests cover all objective
anchors, branch resolution, null-field omission, optional flags, explicit
base/DLC membership, rewards matched to non-cheat authored evidence, source-only
quest exclusion, HTML escaping, all160 activity objectives surviving generic API
serialization, and unchanged acquisition/equipment exclusions. Python compilation
and diff-whitespace checks passed. These are local Django render/API tests, not
a real-browser or authenticated live production acceptance test.
