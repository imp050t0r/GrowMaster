GrowMaster 1.25.29 shows what every bed is doing and removes the weather forecast.

- **Časovnica in Gredice:** a chart of all beds for 12 months around today, or for a chosen year, with growing crops, plans, harvest and finished cycles.
- **Table for all beds:** what is growing, days to harvest, when the bed is free and the next planting. A bed without a plan has a **Načrtuj** shortcut.
- **Every bed:** its own chart and a table with sowing, transplanting, harvest and release dates in the bed details.
- **Warnings:** overdue harvests, and plans that start before the bed is free. If the release date is not known, GrowMaster says so instead of guessing.
- **CSV export for Excel:** all beds together or one bed.
- **Weather forecast removed:** the forecast, the weather line on Home and the frost, rain and wind warnings for sowings are gone. Weather station readings for irrigation and Dynamic DTM are unchanged.

### Upgrade

Create a backup before upgrading. The database structure does not change. `HOME_ASSISTANT_FORECAST_ENTITY` is no longer used and can be removed from `.env`.
