GrowMaster 1.25.16 adds a dedicated **Zalivanje** section and bounded manual watering while keeping production planning, sowing and crop rotation in **Plan**.

- Moves existing irrigation overview, automation, OpenSprinkler zones, sensor integrations, Invertech settings and history into one main section without duplicating control logic.
- Adds manual watering through a configured valve with pressure and duration limits. Automatic irrigation remains disabled until explicitly re-enabled after confirmed idle state.
- Keeps the existing Modbus register allowlist, EEPROM guards, local watchdog, native valve timeout and no-retry behavior for uncertain submissions.
- Retains the latest active-planting harvest-calendar fix and the existing shared-valve production-planning changes.

### Upgrade

Stop irrigation and create a backup before upgrading. **Regenerate and reinstall the Home Assistant package**: the executor fingerprint changed, so the old package blocks command submission and heartbeat renewal. Verify local safety wiring and outage behavior before enabling execution. Unrestricted pump-only/hose operation is not enabled.

The Windows installer uses Docker Desktop and is unsigned. Hardware operation and installation against live farm data have not been tested; no hardware settings are changed by publishing this release.

### Validation

Backend tests, frontend tests and production build passed locally. Installer scripts, data-folder migration self-test, aligned version identifiers and Docker Compose configuration were checked. See the GitHub Actions runs for hosted build results.
