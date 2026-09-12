# Journey UI  -  Phase 1

## Product decision

QuestLog reuses `/soulslike/runs/`; it does not create another destination.
The player-facing navigation label and page language are now **My Journeys**
and **Your Journeys**. The existing URL remains stable so saved links and app
integrations do not break.

A journey joins the build, run, sessions, bosses, collection, and revision
evidence already stored by QuestLog. Those records remain separate internally.

## Journey Card contract

The active card prioritizes:

1. Game and active/completed state.
2. Character/build identity and a direct build link.
3. Latest recorded session and latest victory.
4. Current fight or wall.
5. Observed attempts, attributed deaths, session count, and evidence strength.
6. Whether build-revision evidence exists for that fight.
7. Boss, death, survival, and collection progress.
8. One primary action: **Resume Journey**.

QuestLog does not call an unused build an upcoming journey. Unattached builds
appear under **Choose Your Next Journey** and become journeys only when the
player explicitly starts one.

## TEST isolation

The preview uses the isolated staging database. The Flamelost Radahn journey is
fabricated and the seed command refuses to run when
`settings.IS_NON_PRODUCTION` is false. No production member or run data is
copied.

## Production port gate

- Review desktop and mobile layouts in TEST.
- Verify active, completed, no-wall, no-build, and empty states.
- Run Soulslike run, builder-start, play-session, boss-wall, privacy, and
  template tests.
- Port only the Journey view/template/test changes.
- Do not port `seed_journey_preview.py` or any fabricated records.
- Deploy through the normal production restart and smoke-test process.

## Next phases

1. Give the Journey detail page the shared tabs: Overview, Sessions, Boss
   Walls, Collection, and Build History.
2. Reuse Journey Cards for Community Journeys and add play-evidence badges to
   Community Builds.
3. Publish session, boss-clear, and completed-journey share cards.
