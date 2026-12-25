GrowMaster 1.25.25 knows how much water the pump gives and adds an irrigation test mode.

- **Water and pipes:** Plan → Irrigation has a new section. Enter the pump flow, the pressure behind the inverter, your pipe types and the pipes on each bed. GrowMaster calculates the flow of every bed.
- **Enough water for every valve:** the plan opens only as many valves as the pump can feed. When one closes, the next one that fits opens. A valve that needs more water than there is, or a pipe that would get too much pressure, is refused with an explanation.
- **Test mode:** shows what would be opened and when, without sending anything. Use times from Smart Irrigation, or the same number of minutes for every bed, which also works before anything is planted. A plan can be saved every day at watering time; the last 14 are kept.
- **Smart Irrigation check:** the test shows the duration read from each zone and warns when the zone is set to a different flow than the pipes really give.

Opening valves by this plan is not included yet. Flows are calculated from the pipe data, not measured, and pressure loss in the pipes is not included. The five-second overlap between valves is not part of the test plan.

Before live use, OpenSprinkler stations that should run together must be set to the parallel group (P). Stations in the same sequential group (A to D) run one after another.

### Upgrade

Create a backup before upgrading. The upgrade adds one database table; existing data does not change.
