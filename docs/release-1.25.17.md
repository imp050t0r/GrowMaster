GrowMaster 1.25.17 prepares the Waveshare RS485 TO ETH (C) gateway settings and keeps the Invertech pump locked unless a garden-local Home Assistant executor is explicitly confirmed.

- Adds passive Waveshare gateway settings (address, port, transport, slave ID). Saving them does not contact the gateway, write Modbus registers or enable the pump.
- Adds an executor topology gate. Automatic and manual Invertech starts are blocked unless the executor is set to a Home Assistant running at the garden with an independent safety chain. A home Home Assistant over 4G/Tailscale is not accepted.
- Settings saved by earlier versions, which have no topology, load as disabled instead of failing, so an open manual session can still be closed.
- Adds simulation-only views: safety fault scenarios, a bounded local lease model and a pump/valve timing audit. They never contact hardware.

### Upgrade

Stop irrigation and create a backup before upgrading. **An Invertech setup that was enabled in an earlier version will stop irrigating until its topology is confirmed.** Confirm it only if Home Assistant and the independent safety chain are physically at the garden. The executor fingerprint changed, so regenerate and reinstall the Home Assistant package before any later commissioning.

The simulations are not commissioning evidence. Physical safety wiring, RS485 communication and the inverter have not been tested; no hardware settings are changed by publishing this release.

### Validation

Backend tests, frontend tests and the production build passed locally. See the GitHub Actions runs for hosted build results.
