# Crimson Desert player skills review r1

2026-11-04. Additive presentation package for build1.0.0.3479 / sealed R11.
Quest R2, acquisition-r1, equipment and private account/Journey state are unchanged.

Input: `/mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-skills-review-r1.zip`.
Computed/reviewed/code-pinned SHA256:
`0522bc30b0c20e0f587926cffda9110c735f9b8670c00936f921f9f3bc1f4312`.
No independent publisher checksum sidecar was supplied. All10 manifest artifacts
passed bytes/SHA256/count checks; declared input digests match sealed R11.

All11 original files, including admin evidence and unexecuted reference scripts,
are separately staged at:
`/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11-player-skills-r1`.
No supplied Python script was executed or imported. The reader admits only the
reviewed player schema, exact source aliases and resolved related family IDs.

## Presentation contract

-347 families from529 named source variants;326 base /26 DLC filtered families.
-All529 legacy numeric/package-qualified aliases resolve to canonical family
  pages.1,710 excluded raw source skills remain unavailable; no source fallback.
-Sprint's three aliases render one shared description. Back Hang retains its
  authored airborne context without inventing buttons.
-Character-specific levels stay separate: Armed Combat Kliff6, Damiane5,
  Oongka5. Do not select the largest as a universal limit or combine effects.
-Identical level text is compressed into ranges. Level text tables show only
  when they vary. Single-level actions have no Max skill level badge.
-35 generic upgrades nest under supported families rather than generic pages.
-Package/character filters select variants before family assembly. Old source
  versions stay preserved; no automatic DLC precedence or unlock inference.
-Related skills use authored tree relationships, not mandatory prerequisites.
-No verified skill icons; empty frames are removed, not replaced with broken URLs.
-Eight source titles still contained raw input tokens. Public labels remove
  those unresolved gestures but retain authored “while/during” context. Source
  family IDs and original review text are preserved; no key mapping is guessed.
-The site and Alfador share grouped data, exact alias lookup and official URLs.
  API manifest/domain responses advertise `player-skills-r1`.
-No numeric damage/DPS/cooldown calculation, credential, SQL or write scope change.

## Staging and activation

From `/srv/ch-webserver`:

```bash
chwebsiteprj/bin/python manage.py install_crimson_desert_skills /mnt/gamestoreage1/modding/crimsondesertmods/crimson-desert-3479-player-skills-review-r1.zip
chwebsiteprj/bin/python manage.py build_crimson_desert_player_entities
```

The skills installer reuses the bounded archive/baseline verifier used by the
quest installer, adding joint family/alias validation. It refuses overwrite,
duplicate/unsafe archive paths, hash/input mismatches, invalid aliases, unresolved
related IDs and public descriptions containing control placeholders. Shared
entity projection regeneration is atomic; sealed source data is not rewritten.

No new static assets were introduced. Operator activation:

```bash
sudo systemctl restart casualheroes
```

After restart check the skills list/base326, DLC26, all347; Sprint old URLs
10017/10123/10124; Back Hang; Health; Armed Combat's character limits; empty
frames/badges absent; nested upgrades and related links; filtered detail URLs;
and authenticated Alfador `skills/?id=base:skill:10017`. Refresh controller
discovery and include the skill revision in cache keys. Raw source access must
still require admin. No browser cache/global session flush is needed.

Live verification and restart remain pending. No commit/push performed. Preserve
all staged releases and unrelated worktree changes; any rollback must restore
the skill selection and shared related-link projection together, not reset Git
or reintroduce excluded source records.

Validation:249 combined Crimson Desert/Corvus/Tracker/QuestLink/ER/ERR regression
tests passed with isolated test caches. All347 family detail templates rendered
200 locally; all529 exact aliases resolved. Tests cover base/DLC/character
variant filtering, Sprint/Back Hang text, Health and Armed Combat limits,
compressed ranges, nested upgrades, all1,710 source exclusions, safe HTML and
the authenticated read-only API alias/filter adapter with no-store responses.
Compilation and diff-whitespace checks passed. This is local Django/API test
evidence, not a real-browser or authenticated live production acceptance test.

## Detail filter mismatch correction

Baeklang's Power (`baeklang-s-power-81e2eb9d`) resolves correctly but contains
only`base:skill:1027`. The previous detail view incorrectly returned404 when
`package=dlc/dlc_01` selected no variant. Known families now render200 with a
clear empty-filter message, available source labels and an explicit all-versions
link. No out-of-filter descriptions/effects are substituted. Unknown/excluded
skills remain404; invalid filters remain rejected; API filtering still returns
zero DLC variants for this example. Selectors clarify source versions rather
than claiming which skills are available during DLC gameplay.

This is a view/template correction, not a data or authorization change. Restart
under operator control to activate; no new static assets or cache flush needed.
Validation:252 combined regression tests passed, including the exact reported
Baeklang URL, strict zero-result DLC API filtering, character mismatch messaging,
base/all detail rendering, invalid-filter rejection and unknown-family404.
Live activation/verification remains pending the operator restart.
