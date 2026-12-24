GrowMaster 1.25.19 corrects how the Invertech operating states are interpreted. The number 1.25.18 is skipped because a separate local build already used it.

- Normal running (state 6) and ramp-down to standby (state 8) no longer trip the local watchdog.
- Ramp-down by digital input (state 10) is accepted only after pump permission was removed. If permission is still on, the watchdog aborts and latches a fault.
- State 5 (inverter off, ramping down) no longer allows a start or a pressure write.
- The Invertech panel shows the meaning of the state code.

### Upgrade

Create a backup before upgrading. **Any previously generated Home Assistant package must be regenerated and reinstalled**; an older one is blocked. The garden-local executor lock from 1.25.17 is unchanged, and no hardware settings are changed by this release.

The "Ročna cev" (hose) mode from the separate local 1.25.18 build is not included.

The states follow NASTEC Modbus manual V5.0 and have not been verified on the actual inverter.
