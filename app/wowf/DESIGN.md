# WoW Forever Hub design decisions

## Optional Battle.net character connection

Agreed November 24, 2026. The initial character picker is implemented in source for the current QuestLog session. Durable links and Alfador sharing are deferred.

- Put **Connect Battle.net**, character selection, and disconnect on the **WoW Forever Hub**. Players sign in to QuestLog first and choose whether to connect. Show the selected character across WoW Forever pages and use **My Character** to display the Blizzard snapshot.
- Keep character linking and Alfador sharing separate. Players choose whether Alfador can use the linked character’s available profile data. Treat that data as a dated snapshot. The add-on supplies gameplay context the player opts to share.
- The quest database and Auction House remain available without a Battle.net connection. Players can select their Auction House region, ruleset, and faction manually. A linked character can preselect those fields when available.
- When implementation starts, verify Forever character discovery and profile field coverage before promising automatic gear or talent sync.

### Developer setup

- Client service URL is `https://questlog.casual-heroes.com/mmo/wow-forever/`. Register the exact callback `https://questlog.casual-heroes.com/mmo/wow-forever/my-character/callback/` in Blizzard’s developer portal.
- Configure `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` through the existing QuestLog server secrets file. With either value absent, the picker stays unavailable. The browser receives the client ID only during the OAuth redirect. The server uses the user access token for one character list read and discards it.
- Before activation, confirm the public QuestLog proxy and app access logs omit or redact OAuth callback query parameters, then verify an owner-authorized connection and character selection in each enabled region.
