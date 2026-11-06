# ER/ERR combo and dual-wield contact evidence handoff

Status: missing-source request and proposed export contract, not an implemented
or deployed combo API. Keep ER 1.17.3 and ERR 2.3.8.1 separate throughout.

## What Server A verified

The installed decoded regulation contains:

| Game | AtkParam_Pc rows | BehaviorParam_PC rows |
| --- | ---: | ---: |
| ER | 11,017 | 13,865 |
| ERR | 12,036 | 25,744 |

These supply per-attack damage/status/stance parameters and behavior references.
The existing stance projection deliberately selects only light, heavy, charged
heavy, jumping light and jumping heavy entries (`MOVE_JUDGES` in
`scripts/build_soulslike_stance_release.py`). They are not complete combos.

The current ERR map handoff contains nested regulation and weapon handoffs, but
neither nested archive supplies animation/action-event files. The installed
projection retains metadata for `skill_attack_chains_er_err_2026_09_05.zip`,
including older player action-event exports; that archive was not found in the
checked repository and mounted modding locations. Its receipt alone cannot
recover the events or prove compatibility with current versions.

Do not re-export maps, localization or all regulation tables for this task.
First provide the current missing action/contact linkage. If the older archive
is available, provide its path for inspection, not automatic promotion.

## Required export: only verified contact sequences

Include the original player animation/action-event material and the normalized
projection used to interpret it. Relevant inputs may include c0000 TAE/action
events and player behavior/state-machine data; report which files actually
establish each link rather than treating a filename as proof.

For each supported sequence, supply:

1. Game, exact executable/mod/regulation versions, source paths, SHA-256 hashes,
   decoder version and a manifest covering every delivered member.
2. Exact weapon/moveset routing: equipment regulation ID, behavior variation,
   animation/action identity and conditions. Keep fallback routes explicit and
   distinguish verified routes from candidates and unresolved cases.
3. Input and wield mode: one-handed, two-handed, paired weapon, or two independent
   weapons/powerstance. Include grounded compatibility rules and exceptions;
   equal weapon classes alone are not sufficient evidence.
4. Combo steps and legal transitions: input identity/order, charge state,
   follow-up conditions and loop/finisher boundaries. Include light/heavy chains,
   charged attacks and jumping dual attacks where evidence exists.
5. Every actual contact: unique contact/event identity, owning hand/weapon,
   BehaviorParam_PC reference and AtkParam_Pc ID. A single attack row reused by
   two contacts must remain two contacts when source events prove that reuse.
6. Timing: animation time units/frame rate, event order, activation windows,
   simultaneous groups and end/recovery timing. A hitbox active for several
   frames is not automatically one hit per frame.
7. Hit-registration rules: collision/hit groups, repeat-hit intervals, exclusion
   rules and whether simultaneous hitboxes can damage the same target. Preserve
   unknown rules as unknown rather than summing every event.
8. Conditions and extra effects: attack-state modifiers, projectiles, flat status
   effects and conditions needed to activate them. Distinguish weapon-derived
   buildup from independent attack effects. Preserve explicit zero values.
9. A coverage report listing supported, candidate and unresolved movesets,
   sequences and contacts, with precise missing evidence for each unresolved row.

Supply a compact, versioned JSON/JSONL projection plus the source evidence needed
to validate it. Proposed projection identity: `questlog.player-attack-sequences.v1`.
This is a proposed data-export identity, not a newly registered QuestLog route.
No account, build, Journey, save token or other private player material is needed.

Never infer chronology/contact count from neighboring parameter IDs, row names,
or a summed motion value. Do not reuse vanilla routing for ERR without explicit
version-specific verification.

## How Server A must consume it

- Validate/stage the handoff and provenance before activation; reject unsupported
  game/version routes. Do not replace existing regulation or map releases.
- Resolve each contact to the correct hand's weapon, affinity, upgrade,
  requirements, attributes and explicitly activated effects.
- Calculate weapon damage channels, status buildup and stance per contact, then
  aggregate only the contacts actually belonging to the selected move/sequence.
  Two independent hands need independent calculations, not twice the right hand.
- Apply boss defenses/negation separately to each contact/channel before summing
  boss-adjusted damage. Do not mitigate a combined combo AR as one attack.
- Advance target buildup and resistance/proc state in verified contact order.
  Model decay/timing and subsequent proc thresholds only where supported. A
  target-free contact/sequence total must not imply a verified hits-to-proc count.
- Treat proc-triggered buffs and consecutive-hit effects as explicit state
  transitions, not permanent modifiers retroactively applied to all contacts.
- Show per-step/per-hand and full-sequence damage, buildup and stance with
  assumptions and tradeoffs. Claim damage/buildup per second only when timing,
  recovery and hit-registration evidence supports that calculation.
- Reuse the same calculation contract in the site, authenticated Alfador weapon
  comparison, saved/snapshot build analysis and boss matchups. Discovery must
  advertise actual coverage and version support; no guessed completion flags.

## Acceptance fixtures before release

Include independently traceable fixtures for a normal combo, a repeated-contact
move, a two-weapon attack with unequal upgrades/affinities, a paired weapon and
a combo interrupted early. Include an immune target, a proc between contacts,
an unsupported combination and conflicting/unknown hit registration. Compare
per-contact arithmetic, resulting totals and source evidence for both games.

Keep existing ownership checks, read/calculation scopes, revocation, resource
bounds and non-persistent behavior. No new build-write authority is implied.
