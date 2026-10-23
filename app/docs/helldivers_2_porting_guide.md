# How We Ported Drecq's Helldivers 2 Hub into QuestLog

The most important thing to understand is that we did not simply copy Drecq's website into a folder.

We translated his application from one software architecture into another:

```text
Drecq's application
React + Vite + Base44
        |
        v
QuestLog
Django + templates + SQLAlchemy + QuestLog authentication
```

His design, data catalogs, features, wording, and visual identity were preserved, but the machinery underneath them had to be rebuilt to work inside QuestLog.

## 1. The Original Application

Drecq's ZIP contained a modern JavaScript application:

- React rendered the interface.
- Vite built the JavaScript and CSS.
- Base44 provided user authentication, database-like entities, and backend functions.
- JavaScript files contained the Helldivers armor, weapon, cape, helmet, throwable, and destroyer-module catalogs.
- React components handled pages such as Command Center, Armory, Loadouts, War Records, and Super Destroyer.

That application expected Base44 to exist. QuestLog does not use Base44, so copying the React files directly would have left us with broken imports, missing authentication, and no working database.

## 2. The QuestLog Architecture

QuestLog uses a different collection of layers:

| Layer | What it does |
| --- | --- |
| URL route | Matches a browser address |
| Access middleware | Decides whether the user may open it |
| View | Processes the request and obtains data |
| Service | Communicates with external APIs |
| Model | Defines database records |
| Template | Produces the HTML page |
| Static files | Supplies images, CSS, and catalog data |

The complete request path now looks roughly like this:

```text
Browser
   |
   v
Hub access middleware
   |
   v
Django URL route
   |
   v
Django view
   |-- Helldivers API service
   |-- Static equipment catalog
   `-- QuestLog database
   |
   v
Django template
   |
   v
Rendered HTML page
```

This separation matters. It prevents one giant file from having to handle permissions, database access, API requests, and page design simultaneously.

## 3. Creating the Routes

Every Helldivers page received a QuestLog URL:

- `/helldivers-2/`
- `/helldivers-2/command/`
- `/helldivers-2/planets/`
- `/helldivers-2/builder/`
- `/helldivers-2/armory/`
- `/helldivers-2/destroyer/`
- `/helldivers-2/war-records/`
- `/helldivers-2/embed/`

You can see those mappings in [`app/helldivers_2/urls.py`](../helldivers_2/urls.py).

A route is an address-to-function mapping. For example:

```python
path(
    "helldivers-2/command/",
    helldivers_2_command_center,
    name="questlog_web_helldivers_2_command",
)
```

That tells Django:

> When someone visits this address, execute the Command Center view.

The named route lets templates generate the URL without hard-coding it everywhere. If the address changes later, we update the route instead of every link.

## 4. Building the Public and Authorized Hub Experience

The hub home has two versions:

- Ordinary visitors see the public Work in Progress page.
- VIPs, moderators, and administrators see the actual hub navigation.

That selection happens in the server-side view in [`app/helldivers_2/views.py`](../helldivers_2/views.py).

Conceptually, it does this:

```python
if user_is_vip_mod_or_admin:
    show_full_hub()
else:
    show_public_wip_page()
```

This is why fixing administrator access mattered. The page was not supposed to treat an administrator like an ordinary visitor.

The important security lesson is that we did not rely only on hiding links. Hiding a button with HTML or JavaScript is not access control. Someone can type the address manually.

The actual permissions are enforced before the view runs.

## 5. Adding Hub and Page-Level Access Controls

The Helldivers hub was registered in the central access catalog in [`app/questlog_web/hub_access.py`](../questlog_web/hub_access.py).

It defines:

- A default rule for the entire hub.
- An override for the public home page.
- Individual entries for Command Center, Builder, Armory, Destroyer, War Records, Planets, and Embed.

The effective rule works like this:

```text
Page-specific setting exists?
        |-- Yes: use the page setting
        `-- No: inherit the hub setting
```

That gives administrators the requested flexibility:

- Lock the entire hub.
- Open the entire hub.
- Keep the hub restricted but open one page.
- Open the hub but temporarily restrict one unfinished page.

Newly registered hubs default to VIP, moderator, and administrator access. That is a fail-safe choice: forgetting to configure a new hub does not accidentally publish unfinished functionality.

If the authoritative access configuration cannot be loaded, functional pages also fail closed. The public Work in Progress home remains available.

## 6. Preserving Drecq's Identity

We treated the supplied design and content as Drecq's work, not generic QuestLog material.

The port preserved:

- Yellow-and-black Super Earth styling.
- Original visual layout and terminology.
- Equipment and module data.
- Drecq's name and profile link.
- The 13th Heavy Infantry Division link.
- Casual Heroes integration attribution.

A test checks that the attribution appears across the Helldivers pages instead of being accidentally removed from one template.

This is more than putting a credit in a footer. We preserved provenance inside the converted catalog too:

```json
"provenance": "Drecq - observant-hell-diver-deck.zip"
```

That makes the origin visible to future developers even when they are examining data rather than the website.

## 7. Porting the Equipment Catalog

Drecq stored armor, helmets, weapons, throwables, capes, and destroyer modules in JavaScript modules.

Django cannot conveniently import those JavaScript modules at runtime. Manually copying hundreds of entries would also be risky because typos and missing records would be likely.

Instead, we created [`scripts/port_hd2_catalog.mjs`](../../scripts/port_hd2_catalog.mjs). It imports Drecq's original modules:

```javascript
const armor = await load("src/lib/hub/armor.js");
const weapons = await load("src/lib/hub/weapons.js");
const destroyer = await load("src/lib/hub/destroyer.js");
```

It then produces a dependency-free JSON catalog QuestLog can read.

The converted catalog contains:

- 110 armor entries
- 111 helmets
- 115 weapons
- 22 throwables
- 98 capes
- 30 destroyer upgrades across six departments

This is an example of an **adapter**: code that changes the format of something without changing its meaning.

QuestLog loads and validates that catalog in [`app/helldivers_2/catalog.py`](../helldivers_2/catalog.py).

That module also builds allowlists of valid equipment and module IDs. Those allowlists prevent someone from submitting arbitrary values that do not exist in Drecq's catalog.

## 8. Porting the Live Galactic War Data

Command Center and Planetary Database are primarily read-only views of external Helldivers information.

We moved those API requests to a server-side service in [`app/helldivers_2/service.py`](../helldivers_2/service.py).

This is safer than allowing arbitrary requests from the browser. The adapter:

- Uses predetermined API endpoints.
- Applies a timeout.
- Disables redirects.
- Limits responses to two megabytes.
- Requires the response to contain the expected JSON shape.
- Normalizes external data before templates use it.
- Retries once for a temporary failure.
- Uses cached data when appropriate.
- Fails softly when the external service is unavailable.

"Normalize" means converting inconsistent outside data into a predictable internal structure.

For example, the external API may use inconsistent capitalization, nulls, or nested values. The service transforms those into the specific strings, numbers, and lists our templates expect.

This keeps API irregularities out of the HTML templates.

The Planetary Database view then performs bounded filtering in [`app/helldivers_2/views.py`](../helldivers_2/views.py). It only accepts known filters and limits search input to 80 characters.

## 9. Replacing Base44's Database

The original application used Base44 entities. QuestLog needed equivalent database tables.

We created four native models in [`app/helldivers_2/models.py`](../helldivers_2/models.py):

| QuestLog table | Purpose |
| --- | --- |
| `web_hd2_characters` | Player characters and equipment |
| `web_hd2_loadout_templates` | Reusable loadouts |
| `web_hd2_destroyers` | Destroyer names and upgrades |
| `web_hd2_war_records` | Player statistics and war history |

Every record has an `owner_id` connected to a QuestLog user.

That is one of the most important security decisions in the port. A database query must effectively say:

```python
record.id == requested_id and record.owner_id == current_user.id
```

Without the second condition, knowing another record's numeric ID might allow one player to edit or delete someone else's information. This problem is commonly called an **insecure direct object reference**, or IDOR.

The models also contain `source_id`:

```python
source_id = Column(String(128), nullable=True, unique=True)
```

This is our bridge for a possible future Base44 data import. If Drecq gives us existing production records later, we can retain the old Base44 identifiers and avoid importing the same record twice.

We have prepared for an import, but we have not claimed to migrate data we do not possess.

## 10. Creating the Tables Safely

Defining a model does not automatically guarantee that its table exists in production.

The storage command in [`app/helldivers_2/management/commands/ensure_helldivers_2_storage.py`](../helldivers_2/management/commands/ensure_helldivers_2_storage.py) creates only the four Helldivers tables and then verifies each one exists.

It uses `checkfirst=True`, so running it again does not blindly recreate existing tables.

That command was successfully run, and the four tables were created.

This illustrates a deployment distinction that often gets lost while vibe coding:

```text
Writing a model
does not equal
creating its database table
does not equal
reloading the web service
does not equal
verifying the live website
```

Those are four separate states and should always be reported separately.

## 11. Rebuilding Base44 Actions as Django CRUD

CRUD means:

- **Create** a record.
- **Read** existing records.
- **Update** a record.
- **Delete** a record.

The original Base44 actions had to be implemented as native QuestLog operations in [`app/helldivers_2/views.py`](../helldivers_2/views.py).

For example, creating a character now follows this flow:

```text
Player submits form
        |
        v
Django verifies the request and CSRF token
        |
        v
View validates names, levels, and equipment
        |
        v
QuestLog user becomes the owner
        |
        v
Database transaction saves the record
        |
        v
Browser is redirected back to the page
```

The same general pattern was applied to:

- Characters
- Loadout templates
- Destroyers
- Destroyer upgrades
- War records

The views impose length and number bounds, validate gear against Drecq's catalog, and reject writes from invalid or disabled users.

War Records has an additional relationship: a war record may refer to a character, but the selected character must belong to the same current user.

## 12. Rebuilding the Interface as Templates

Drecq's React components became Django templates:

- [`hub.html`](../helldivers_2/templates/helldivers_2/hub.html)
- [`preview.html`](../helldivers_2/templates/helldivers_2/preview.html)
- [`command_center.html`](../helldivers_2/templates/helldivers_2/command_center.html)
- [`planets.html`](../helldivers_2/templates/helldivers_2/planets.html)
- [`builder.html`](../helldivers_2/templates/helldivers_2/builder.html)
- [`armory.html`](../helldivers_2/templates/helldivers_2/armory.html)
- [`destroyer.html`](../helldivers_2/templates/helldivers_2/destroyer.html)
- [`war_records.html`](../helldivers_2/templates/helldivers_2/war_records.html)
- [`embed.html`](../helldivers_2/templates/helldivers_2/embed.html)

The shared shell reduces duplication between pages, although the repository still needs the larger organizational refactor already identified and documented.

We also fixed visual integration issues along the way:

- An administrator was incorrectly seeing the Work in Progress version.
- The game card initially failed to load appropriate IGDB artwork.
- The temporary fallback art was poor.
- The small HD2 icon needed transparency.
- Selected navigation and filters had unreadable dark-on-dark states.
- The ordering became SoulsLike, Survival, Final Fantasy XIV, and Helldivers 2.

## 13. The Embed Mistake

During the port, the Embed page was incorrectly replaced with a "Protected During Development" message.

Security did not require eliminating the generator interface. Access control and external iframe policy are separate issues. After that assumption was corrected, the actual generator interface was restored.

The distinction is:

- Hub Access decides who may open the Embed page.
- Frame policy decides which external websites may embed QuestLog content.
- The generator produces snippets.
- The destination routes must still be reachable by their intended audience.

The generator is restored, but arbitrary external iframe support still requires an explicit allowed-origin policy. The site's framing protection should not be weakened globally just to make one feature work.

This is also a requirements lesson: a security concern does not authorize silently changing a requested product feature. When the correct product decision is unclear, ask.

## 14. What Testing Covered

The focused Helldivers and access-control test set reached 45 passing tests during the port.

Tests cover areas such as:

- Public Work in Progress access.
- VIP, moderator, and administrator permissions.
- Hub-level and page-level overrides.
- Route registration.
- Drecq and community attribution.
- Selected navigation readability.
- API response limits and failures.
- Cached and fail-soft external data.
- Catalog loading and validation.
- Owner-scoped player records.
- Template availability.
- The restored Embed generator.

Testing does not prove that software has zero bugs. It provides repeatable evidence that known contracts continue working when the code changes.

The main focused test files are:

- [`app/test_hub_access.py`](../test_hub_access.py)
- [`app/helldivers_2/tests/test_service.py`](../helldivers_2/tests/test_service.py)
- [`app/helldivers_2/tests/test_port.py`](../helldivers_2/tests/test_port.py)

## 15. What Is and Is Not Complete

### Ported

- Hub shell and navigation
- Original visual identity
- Attribution
- Command Center
- Planetary Database
- Character Builder and loadouts
- Armory catalog
- Super Destroyer
- War Records
- Embed generator
- QuestLog persistence structure
- Hub and page access controls
- Future Base44 import identifiers

### Not Yet Equivalent to Completely Finished

- Existing Base44 player records have not been imported because we do not have them.
- Arbitrary external iframe origins have not been authorized.
- The repository-wide app, template, and data organization still needs its deferred audit and refactor.
- Source validation, static collection, database setup, service reload, and live verification must continue to be reported separately.

## 16. The Main Lesson

When porting an application, think in responsibilities rather than files.

Ask:

1. What displays the interface?
2. What owns authentication?
3. What enforces authorization?
4. What stores user data?
5. What talks to outside services?
6. What validates input?
7. What is static reference data?
8. What must survive deployment?
9. What proves that the behavior still works?

Once you can answer those questions, you stop vibe coding a pile of files and start designing a system.

Drecq supplied the product: the design, feature ideas, domain data, and identity. Our work was making that product native to QuestLog without pretending Base44 still existed underneath it.
