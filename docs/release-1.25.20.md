GrowMaster 1.25.20 fixes Smart Irrigation reading, applies crop rotation by years and uses each variety's own planting calendar.

- **Crop rotation covers the last 4 years** when sowing, in suggestions, in the production planner and when moving a succession. Previously sowing checked only the last crop and suggestions checked the last 4 cycles.
- **Suggestions use the variety's own planting calendar.** Out-of-season varieties are left out, protected-only months are marked, and mushrooms are no longer offered for beds. Sowing outside the calendar shows a warning.
- Leaf mixes with an unlisted composition count as Asteraceae, Amaranthaceae and Brassicaceae for rotation.
- **Smart Irrigation 2026.12 values are read correctly** (duration unit `s`, calculation time without a time zone). A calculation is valid for its own day.
- Beds that only have a Smart Irrigation zone and a station linked no longer need a soil profile for the daily check.
- New default irrigation mode: Smart Irrigation calculates, Home Assistant runs OpenSprinkler and credits the water balance. GrowMaster only keeps Kc in sync and does not open valves. The previous GrowMaster mode stays available and is kept where it was already enabled.

### Upgrade

Create a backup before upgrading. Run only one of the two irrigation modes: watering from both Home Assistant and GrowMaster would water twice. The Invertech lock is unchanged.

Rotation depends on recorded plantings. Enter past crops, otherwise GrowMaster can only say that no history exists.
