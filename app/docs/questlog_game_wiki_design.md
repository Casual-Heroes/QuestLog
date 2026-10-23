# QuestLog game wiki design standard

Status: accepted product and implementation standard

This is the shared contract for every QuestLog game wiki. Elden Ring and
Elden Ring: Nightreign are the reference experience. A game may have its own
visual theme and data adapter, but it must not invent a different information
architecture or expose source-data vocabulary to players.

## Player experience

Every wiki answers three questions quickly: what is it, where do I find it,
and what is it connected to? Pages are written for players, not for the people
who imported the data.

- Use the in-game or clearly normalized player-facing name everywhere.
- Never display debug names, source identifiers, table names, revision numbers,
  extraction notes, provenance panels, or technical-record accordions.
- Do not publish helpers, colliders, encounter phases, search areas, triggers,
  placeholders, test records, or duplicate variants as separate wiki entries.
- Keep useful facts, acquisition, crafting, drops, locations, related records,
  and map actions close to the title they explain.
- Empty data is omitted. It is not replaced with fabricated text or positions.

## Shared information architecture

The wiki shell contains Overview and World followed by first-class catalog
tabs appropriate to the game. Search is not a navigation destination when it
is already persistently available in the site or wiki header. Equipment and
content types are not hidden behind unrelated filters. Enemies and Bosses are always separate tabs;
Dungeons and Locations are also separate tabs.

The full shared vocabulary is Items, Weapons, Armor, Spells, Ammunition,
Materials, Consumables, Building, Crafting, Quests, NPCs, Enemies, Bosses,
Dungeons, Locations, and Skills. Games show the applicable subset in the same
order.

The overview uses category cards with a plain-language summary, result count,
and clear open action. Category pages use the same hierarchy as ER/ERR:
breadcrumb, title and summary, category navigation, bounded search and filters,
result count, and responsive results. Detail pages use title, game description,
at-a-glance facts, acquisition or crafting, related records, and map actions.

## Crafting and quest graph

Crafting pages are decision pages, not database dumps. Every recipe should
answer where it is made, who or what unlocks it, its real non-zero
requirements, what it produces, why that output matters, and whether a quest
awards or unlocks it. Engine zeroes and raw workshop hashes are never shown as
requirements.

Quests, NPCs, items, recipes, and rewards form one shared graph:

`Quest -> giver or source -> objectives -> rewards and recipe unlocks -> item -> acquisition and crafting uses`

Each applicable detail page links both directions through this graph. Quest
pages show their source, objectives, recommended level, item rewards, and
recipe unlocks. NPC pages show their quests and workshop recipes. Item pages
show quests that reward or require the item. Recipe pages show the relevant
NPC or station, unlock quest, result purpose, and later recipes that consume
the result. Missing relationships are omitted rather than guessed.

Quest titles remain visible for navigation, but quest solutions are protected
by default. Givers, locations, objectives, rewards, unlocks, and other quest
details begin inside a closed spoiler panel. The player must explicitly reveal
that panel on each quest page; the wiki never assumes consent to spoilers.

## Naming and grouping

Source identifiers are retained internally only for stable joins and routing.
Each adapter must project a public identity before templates, search, APIs, or
bots receive a record.

- Remove type prefixes such as `Enemy`, `Boss`, `Item`, and `MapLabel`.
- Expand camel case and separators, remove tier and variant codes, and preserve
  recognized proper names.
- Collapse phases, appearances, duplicates, and component templates under one
  encounter or place.
- Classification is explicit. A substring filter is not a substitute for a
  Bosses, Dungeons, or Locations catalog.
- Search may match internal aliases server-side, but results display only the
  public identity.

## World experience

A world page may show a map only when verified coordinates and a compatible
map image exist. Otherwise it is a searchable world guide grouped by place
type. It must never fabricate pins or imply that an atlas is a live map.
Once coordinates exist, detail pages and bot results deep-link to the same
canonical map record rather than rebuilding links independently.

## Shared delivery contract

HTML, JSON APIs, Discord, and Fluxer consume the same player-facing projection.
None may expose internal source fields or create a second naming system. The
public API provides names, useful facts, category, and canonical QuestLog links.

## Release gates

Before publication, each wiki must prove:

- every visible category has a route, navigation entry, useful description,
  and at least one valid record;
- Bosses are absent from Enemies and have their own tab;
- Dungeons are absent from general Locations and have their own tab;
- representative debug identifiers resolve to expected player-facing names;
- no visible HTML or API payload contains technical provenance or raw source
  identifiers;
- search, filters, pagination, details, world links, mobile layouts, and empty
  states work;
- focused tests pass, followed by the surrounding wiki regression suite.

Source validation, code validation, commit, push, process reload, and live
deployment are separate states and are reported separately.
