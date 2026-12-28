GrowMaster 1.25.28 makes daily work simpler and connects modules that already existed.

- **Home:** overdue tasks come first, followed by today and the next seven days. Seed and sowing cards appear only when they need attention.
- **Floating buttons removed:** POS, backup and licence are in **Orodja** in the header. Online seed search is inside the Seed Center, which opens from **Več → Seme**.
- **Empty beds:** one shared planning task replaces a separate task for every bed. In November and December it is due on 15 January, otherwise within seven days. Low-priority suggestions are no longer preselected.
- **Tasks and beds:** the list is shown first and the entry form opens with **+ DODAJ**. Overdue tasks are always visible in Opravila.
- **Več:** modules are grouped into Pridelava, Prodaja, Finance and Sistem.
- **Shortcuts:** plan a bed or record a harvest directly from a task or bed, with the bed already selected. Bed cards show this year's profit and harvest.
- **Weather:** the daily forecast is read from the existing Home Assistant connection. Frost, at least 10 mm of rain or wind of at least 40 km/h is shown as a warning and never blocks a sowing. Rain and wind are ignored for beds in a tunnel or greenhouse. Weather never starts or stops irrigation.

### Weather setup

GrowMaster uses `weather.forecast_home`, or the first available `weather.*` entity. To choose another one, set `HOME_ASSISTANT_FORECAST_ENTITY`. WS90 values are shown from the sensors already listed in `HOME_ASSISTANT_WEATHER_ENTITIES`.

### Upgrade

Create a backup before upgrading. The database structure does not change. Existing tasks are kept.
