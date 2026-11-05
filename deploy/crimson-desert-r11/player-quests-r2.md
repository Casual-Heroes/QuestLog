# Crimson Desert player quests review r2

2026-11-04. Supersedes the player quest R1 overlay only. Sealed R11 equipment,
acquisition-r1, game version and private Journey state remain unchanged.

Supplied archive:
`/mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-quests-review-r2.zip`.
Computed/reviewed/code-pinned SHA256:
`c9a75c2ec88be2c2b95a0aafaa2a7ffd6388add254cbb20ffbb5d37e203abcd2`.
No independent publisher checksum sidecar was supplied. All9 manifest artifacts
passed bytes/SHA256/JSONL count checks. Declared input hashes match sealed R11.

All10 original files are separately staged, without executing archive Python:
`/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11-player-quests-r2`.
R1 remains preserved in its original directory; nothing was overwritten there.

## Corrections

-91 reviewed quest lines /1,148 objectives, down from92 /1,151 because one
  punctuation-only quest and punctuation/internal objectives are excluded.
-96 activities /1,464 objectives remain separate.75 quests retain authored rewards.
-`base:questinfo:1000373` (`???`) is absent from list, search and quest detail;
  its old URL returns404. No title is inferred from its developer symbol.
-Reader-level guard rejects punctuation-only, encoded/fullwidth punctuation,
  untranslated/developer and placeholder names even in the old R1 feed.
-Removed-objective links are pruned, parent/initial references cleared, and
  counts recomputed. No new branches or walkthrough order are invented.
-`show_objective_count=false` hides list/detail count badges while retaining
  available objective content. Unknown giver/location/walkthrough stays absent.
-API discovery/domain metadata reports `player-quests-r2`. Large activity
  graphs remain complete in generic record responses. No scope/write expansion.
-Shared player relationship projection was regenerated against the R2 selection,
  so it cannot link back to the excluded quest. Raw review evidence stays private.

## Reproduce and activate

From `/srv/ch-webserver`:

```bash
chwebsiteprj/bin/python manage.py install_crimson_desert_quests /mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-quests-review-r2.zip
chwebsiteprj/bin/python manage.py build_crimson_desert_player_entities
```

Installer refuses overwrite, wrong archive/baseline hashes, unsafe paths and
invalid objective graphs. No SQL, credentials, production restart or Git writes.
The rebuilt shared projection is atomically replaced in ignored runtime storage.
No new static asset; existing R11 icons remain unchanged.

Operator activation:

```bash
sudo systemctl restart casualheroes
```

This clears old per-worker lists/details/relationship caches without flushing
unrelated session caches. Alfador must refresh discovery and include the new
quest revision in cache keys. After restart verify quests91 / activities96,
`quests/1000373/`404, Hernand in Chaos35 objectives, optional/branch links,
false count badges hidden, and retained acquisition/equipment exclusion behavior.

Local source/staging checks do not prove authenticated live production behavior.
No restart/commit/push performed. Rollback requires coordinated source selection
and related-link projection regeneration under operator control; preserve both
quest stages and never restore placeholder visibility or raw-source fallback.

Validation:235 combined Crimson Desert/Corvus/Tracker/QuestLink/ER/ERR regression
tests passed with isolated test caches. All187 R2 quest/activity detail pages
rendered200 locally; the excluded quest detail raised404. Tests exercise old R1
feed guarding without mutation, Unicode/HTML-encoded punctuation, graph pruning,
false count flags, complete160-objective API graphs, reward evidence and
unchanged acquisition/exclusion controls. Compilation/diff-whitespace checks
passed. These are local Django tests, not authenticated live browser acceptance.
