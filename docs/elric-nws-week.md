# Elric US weather candidate

Server A alone reads api.weather.gov. Dashboard locations come from the
2025 US Census Gazetteer place and ZIP Code Tabulation Area national files.
The generator removes common legal suffixes, rounds representative points
to one decimal and removes identical rows. ZIP areas approximate postal
coverage. US places and ZIP search are local. Existing saved places stay
untouched. Unsupported NWS points have no alternate provider.

Source directory https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/
* 2025_Gaz_place_national.zip SHA-256 49644173a453469d9bd77fb7a493b027f87567e209edaf2078aac7543ac2ee29
* 2025_Gaz_zcta_national.zip SHA-256 51516a4283bab5cd2376eec75609ddc4b363a18297e8adeeaac7b03cf7c84dbe

## Deployment boundaries

Both new switches default off. ELRIC_NWS_DASHBOARD_ENABLED controls the
dashboard and Desktop Your Day observations. Set it to true on the web
service only at approved cutover to retain current conditions. Observations
use the newest valid temperature among at most twelve reports from the first station returned for the grid, up to three hours old, cached
for up to ten minutes. Device coordinates remain a one-shot dashboard
action. The weekly view opens on demand for the saved place. Refreshing
current conditions never requests the week.

ELRIC_NWS_WEEK_ENABLED enables the two new private operations with the
existing NWS reader and its service flag. Require the same authenticated
owner, device, Personal choice and alert permission. Do not set until
Core has accepted fixtures. No change to polling or to existing wire shapes.
Keep retired provider credentials out of the new service configuration.
Retire old secrets through the owner's release process once recovery is
verified. No credential or schema change is made by the source patch.

Verify the signed-in dashboard, fresh station observation, date coverage,
amounts including missing totals, warning language, denial after withdrawal
and both Core limits using approved staging first. Verify the public research
registry, Tracker and served assets on the exact release. Roll back by
disabling the two new Core tools first and restoring the prior application,
assets, matching registry and service configuration together. Recheck all
four Core lookups. Do not change anyone's saved city or consent.
