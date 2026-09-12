# QuestLog builder product contract

Status: required

QuestLog has one builder product. Elden Ring and Elden Ring Reforged define
the canonical builder experience. Every additional game must extend that
experience instead of introducing a separate builder design.

## Required shared experience

Every builder must retain the same:

- compact Builder header, game switcher, and action placement;
- responsive three-column desktop layout and Character / Equipment / Summary
  mobile navigation;
- equipment-slot, picker, panel, tab, and calculation visual language;
- Save, Reset, History, Intelligence, public-sharing, and run-entry patterns
  whenever the underlying feature is available;
- version-history behavior and player-facing terminology;
- mobile sizing, accessibility, and CSP-safe interaction patterns.

Game-specific mechanics belong inside the shared frame. A Shell may replace a
starting class, Tarstones may replace Talismans, and a game may expose different
statistics, but those differences do not justify a different page hierarchy or
an unrelated set of controls.

## Implementation rule

Before a new game builder is shipped, its implementation must either:

1. plug a game-specific panel/data adapter into the shared SoulsLike builder;
   or
2. use the same builder frame while an adapter is being completed, without
   inventing an independent design system.

Mortal Shell II is the first migration governed by this contract. Any future
builder work must treat this document as an acceptance requirement.
