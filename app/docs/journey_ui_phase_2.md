# Journey UI  -  Phase 2

## Product decision

The SoulsLike experience is now journey-first in TEST:

- **My Runs** is renamed **My Journeys** everywhere while retaining the stable
  `/soulslike/runs/` route.
- **My Builds** becomes the **Build Workshop** rather than a file-management
  list.
- The SoulsLike Hub leads with the player's next action instead of presenting
  every internal tool and community counter at once.

## Build Workshop contract

Builds are grouped by what the player has actually done with them:

1. **In Use**  -  connected to an active journey.
2. **Drafts**  -  saved theorycraft with no recorded journey evidence.
3. **Proven in Play**  -  connected to one or more completed journeys.
4. **Archived**  -  retained for history and comparison.

The Workshop supports Elden Ring, Elden Ring Reforged, No Rest for the Wicked,
and Mortal Shell II. Journey association is keyed by game and build ID, with a
game-scoped name fallback for older records. This prevents equal numeric build
IDs from different games from being attached to the wrong journey.

## Hub contract

The Hub answers one question first: **What should I do next?**

- A returning player sees the active journey, current wall, and Resume action.
- A player without an active journey sees a direct plan/start path.
- Game destinations remain prominent without dominating the page.
- The core loop is explicit: plan the build, play the journey, remember the
  result.
- Community totals appear only when there is real activity to show.
- The unfinished standalone completion-tracker landing page is not linked from
  the Hub, game pages, or primary navigation. Journey Record and Journey
  Collection point to the collection data that already belongs to real runs.

## TEST verification

- Authenticated requests for the Hub, Build Workshop, and My Journeys return
  HTTP 200 and contain their expected journey states.
- The targeted navigation, Hub, Workshop, and Journey test set passes.
- All edited journey templates compile.
- No production files or production member data are used for the preview.

## Next phase

Apply the same evidence model to Community Builds and Community Journeys:
Theorycrafted, Currently Testing, Boss Cleared, and Completed Journey. Reuse the
same card language and visual hierarchy rather than creating another isolated
page pattern.
