# ZDS Invertech 1150: GrowMaster and local Home Assistant

Implemented against GrowMaster 1.25.14 (27d1cf9). Disabled by default. This is
source implementation and an HA package generator, not a deployed installation
or evidence of a successful physical safety test.

## Architecture

GrowMaster retains water-demand decisions, WH51 readiness, WS90/ET0 inputs,
Smart Irrigation Kc/recalculation checks, shared-valve checks and daily run
deduplication. Up to 100 station mappings and two OpenSprinkler controllers are
accepted. The existing bed and sensor data model is unchanged.

GrowMaster -- Tailscale/OpenWrt -- local Home Assistant -- LAN RS485/Ethernet
gateway -- Invertech. Home Assistant and the gateway must be at the irrigation
site. The Modbus and OpenSprinkler safety path must not depend on WAN/Tailscale.
Only HA is the RS485 master. Choose `rtuovertcp` for a transparent serial server,
or `tcp` for a gateway translating Modbus TCP to RTU. Set matching slave, baud,
parity and stop bits on the gateway/inverter locally; the code does not rewrite
communication parameters. The supplied host/IP and entity names are examples.

Keep the gateway on the local LAN; no public Modbus port forwarding. OpenWrt
routes the necessary HA access over the existing Tailscale network. No router,
Tailscale ACL or device setting is changed by this implementation.

## Registers and EEPROM

The operator supplied NASTEC Service's confirmation of the Invertech table and
the V5.0 manual location: <https://service.nastec.eu/en/manuals>.
Indexes are converted to wire addresses by subtracting one. The public V2.0
manual also explicitly documents this addressing convention:
<https://manuals.nastec.eu/nastec/modbus/v2/en.pdf>.

| Index | Wire address | Meaning / conversion |
|---|---:|---|
| 1052 | 1051 | Requested pressure, raw / 10 bar; only writable value |
| 5152 | 5151 | Measured pressure, raw / 10 bar |
| 5153 | 5152 | Updated pressure setpoint, raw / 10 bar |
| 5155 | 5154 | Motor current, raw / 10 A |
| 5156 | 5155 | Motor frequency, raw / 10 Hz |
| 5157 | 5156 | Power, raw × 100 W |
| 5161 | 5160 | Operating status |
| 5162 | 5161 | Active alarms, low word |
| 5213 | 5212 | Active alarms, high word |
| 4034 coil | 4033 | P024 EEPROM enabled; read only |

HA exposes raw sensors; `/invertech/status` converts units once and combines
both alarm words. Measurements older than 20 seconds, future timestamps,
missing values, nonintegers and out-of-range values are rejected.

P024 OFF is necessary but not sufficient: pressure writes while inverter OFF
still wear EEPROM. Setpoint writes therefore require ON status 2 or 4 (motor stopped),
fresh P024 OFF and no alarm. Other states are conservatively blocked.
Setpoints are written only when changed and acknowledged through fresh 5153.
Units must be commissioned as bar. Inverter startup, input function and polarity
must be configured on site so removing pump permission inhibits the motor while
the inverter remains ON (typically status 4).

Register 1001 is never written: NASTEC confirms start/stop always writes EEPROM.
Coil 4043 is not changed: redefining input polarity without knowing the wiring
can start a motor. A separate local permission contact handles frequent stops.

## Local safety and execution

The HA package starts with its fault latch ON after every HA restart. A mapped,
fresh physical safety-chain input and an independent fail-open pump-permission
watchdog/contact are prerequisites. A normal latching network relay or an HA
input_boolean is not a suitable substitute. The independent circuit must remove
permission if HA, its local network, or its output controller fails. Its design,
wiring and timing cannot be established from the available project files.
OpenSprinkler's running sensor confirms controller state, not mechanical valve
position; include hydraulic/flow protection and inverter dry-run/overpressure
protection in the commissioned safety chain.
The safety input and all configured running sensors must report at least once
every 20 seconds, even when unchanged. Event-only entities cannot satisfy this
freshness contract; configure periodic reporting before enabling execution.

One local job executes at a time, with no queued future jobs. GrowMaster persists
intent before sending it and does not retry pending, uncertain or submitted
jobs. HA validates the allowlisted station, pressure, duration and 15-second
submission expiry. It verifies all configured stations idle, sets/acknowledges
pressure while inhibited, opens the valve with a controller-native time limit,
confirms running state, then enables the pump. Runs shorter than 30 seconds are
blocked. The pump is stopped 15 seconds before the valve's hard time limit;
valves are explicitly closed only after a new zero-frequency sample. If stop
confirmation fails, explicit valve closure is withheld and the hardware timer
remains the final bound. Actual powered watering time is therefore shorter than
the requested valve runtime. No water-ledger credit is recorded from submission.

GrowMaster renews a 30-second heartbeat every 10 seconds while both automation
and Invertech are enabled and the installed package fingerprint matches. The
local HA watchdog checks every 2 seconds. Lost/stale heartbeat, telemetry,
permission/safety state, active alarms, excessive pressure, loss of a running
valve, or an unexpectedly terminated run script invokes a latched abort:
cancel the run, remove pump permission, await fresh zero frequency, stop valves.
HA startup/shutdown invokes the same abort. There is no automatic fault reset or
automatic replay after connectivity returns. A13 is monitored, but the WAN-loss
protection does not rely on A13 being raised.

No overlapping valve transitions are enabled in this execution path. Each job
stops before the next; the older sequence preview remains a simulation. This
avoids treating its fixed-delay preview as verified hardware control.

## Configuration and installation

1. Use a single GrowMaster backend worker (the existing deployment model).
   Configuration and scheduler writes are serialized within that process.
2. With automation disabled, populate `deploy/invertech.example.json` with the
   actual gateway, safe pressure limit, pump-permission and safety entities,
   controller entities, station running sensors and per-station limits.
3. Send this object to authenticated `PUT /api/irrigation/invertech/config`.
   Credentials remain in the existing encrypted HA configuration. No new token
   or environment variable is introduced.
4. Save authenticated `GET /api/irrigation/invertech/ha-package` as a local HA
   `packages/growmaster_invertech.yaml`. Its JSON content is valid YAML. Enable
   HA packages through the installation's existing configuration, validate it,
   and restart HA. Verify the generated entity IDs match exactly (HA may retain
   renamed IDs in its entity registry). Review the generated local station list.
5. Check authenticated `GET /api/irrigation/invertech/status` against the inverter
   display. Confirm pressure units, register scaling, P024, ON-with-inhibit and
   the physical safety-chain behavior. Fault-test WAN, gateway, HA power and
   valve-link loss locally before commissioning. The native valve timeout must
   be safe even if the pump-stop confirmation cannot be obtained.
6. Only after those tests, save `commissioned: true`, `enabled: true`, enable
   existing automatic irrigation, and manually clear
   `input_boolean.growmaster_invertech_fault`. A package settings change requires
   regeneration/reinstallation; a fingerprint mismatch stops heartbeat renewal.

The existing five-minute decision loop submits at most one ready station per
pass. Both WH51 and Smart Irrigation decisions use the local executor when
enabled. Smart Irrigation still must finish fresh recalculation after Kc updates.
Disable automation or Invertech to stop renewing the local lease; allow up to
32 seconds plus motor ramp-down. This is not an emergency-stop button.

Relevant API: GET/PUT `/api/irrigation/invertech/config`, GET
`/api/irrigation/invertech/status`, GET `/api/irrigation/invertech/ha-package`.
The irrigation screen includes a **ZDS Invertech 1150** panel for connection,
safety entities, up to 100 station settings, a timestamped telemetry snapshot,
and download of the generated HA package. Saving settings always disables
execution. Editing a connection or limit clears the local-commissioning
confirmation; enabling is a separate action available only for saved, confirmed
settings. Download requires saved settings and does not install the package.

The implementation uses documented HA Modbus actions and OpenSprinkler
`run_station` / `stop`, not the deprecated `opensprinkler.run` for execution:
<https://www.home-assistant.io/integrations/modbus/>,
<https://github.com/vinteo/hass-opensprinkler#using-actions>.

Tests cover decoding, freshness, EEPROM guards, both alarm words, duplicate and
uncertain submissions, 100 mappings, API configuration, heartbeat gating and
the actual generated Jinja conditions. They do not replace HA's configuration
validation or physical commissioning. Jinja2 is a development-test dependency
only; production requirements are unchanged.


## Separate irrigation navigation and manual operation (2026-12-09)

The main navigation now opens Zalivanje, rendering the existing IrrigationPlanner
once. Plan keeps production, seed planning, succession/rotation and fertilization;
its former irrigation position links to Zalivanje. Existing /api/irrigation paths,
data files, tables and mappings are unchanged. The previous UI had no URL router.
New #irrigation and #zalivanje links also accept #plan/irrigation and
#planning/irrigation aliases (with an optional leading slash).
Desktop navigation is on the left at widths >=1280px; narrow screens retain the
existing responsive navigation, with six items including Zalivanje.

Manual operation uses POST /api/irrigation/manual-irrigation/start with station,
pressure_bar and run_seconds. Only commissioned, enabled, mapped stations are
accepted. Pressure must be positive, in 0.1 bar steps, and no higher than the
station's configured automatic pressure or the global maximum. Duration is 30s
through the station maximum. This supports a supervised configured outlet, not
an unrestricted hose/pump-only mode. There is no independent raw Modbus write.

The existing submit_one and local HA run script execute both automatic and manual
jobs. Starting manual operation persists the manual lock and disables automation
before contacting HA. A second request is rejected while that lock exists,
including after an uncertain response or backend restart. The bounded manual
lease renews only until its stored deadline; the HA watchdog, native valve timer,
P024/ON guard and stop sequence remain in force. A browser is not the safety timer.
GET /manual-irrigation reports sessions and history; submissions do not credit
the water ledger as completed irrigation.

POST /manual-irrigation/stop revokes renewal before requesting the existing
latched HA abort. Network failure is reported as uncertain, never as confirmed
stopped. POST /manual-irrigation/finish requires the local lease grace period,
fresh zero motor frequency, fresh pump/valve OFF states and idle scripts. It
archives the session and leaves automation disabled. An operator must clear
any local HA fault and separately enable automatic irrigation. No interrupted
manual command is replayed.

The package fingerprint now includes executor version 2 because the local script
accepts bounded manual pressures. Regenerate and reinstall the HA package before
using this version: an older package blocks both dispatch and heartbeat renewal.
This deliberately fails closed; deploy while irrigation is idle. No device,
Home Assistant installation or live database was modified by these source edits.
Hardware commissioning and HA configuration validation remain required.


## Waveshare RS485 TO ETH (C) pre-installation (2026-12-11)

The garden's Waveshare RS485 TO ETH (C) was reported reachable from the
home Home Assistant on `192.168.8.254:502` (TCP connection exit code 0).
This verifies network reachability **only**, not Modbus RTU responses.
The ZDS Invertech 1150 has **not yet been installed**.

For the Waveshare C, set TCP Server, Modbus TCP to RTU, TCP port 502,
9600 baud, 8 data bits, no parity, 1 stop bit, and the actual gateway IP.
Select `tcp` rather than `rtuovertcp` in GrowMaster. The UI offers a
Waveshare C shortcut that changes the transport and port, preserves the
entered address and stations, and clears commissioning approval. It does not
contact the gateway, save settings, arm the inverter or change HA.

**Safety architecture discrepancy requiring hardware design:** the user's
existing Home Assistant runs at home on Raspberry Pi 4, while the garden
router/OpenSprinkler/Waveshare are at another site over 4G/Tailscale.
The implemented HA watchdog and pump-permission executor were designed for
a **local garden HA**, and therefore must **not** be enabled against the remote
home HA as a substitute for an independent garden-side safety controller.
A suitable physically independent local watchdog/interlock and valve/pump
stop strategy must be designed, installed and tested before commissioning.
Until then keep `enabled: false`, `commissioned: false`; do not install
the generated package as an active pump controller. Any future safe local
executor must be verified before enabling automatic or manual irrigation.


## GrowMaster passive gateway setup (PR #91)

`GET /api/irrigation/invertech/gateway` reads separately stored gateway
settings. `PUT /api/irrigation/invertech/gateway` validates and saves the
gateway host, TCP port, `tcp`/`rtuovertcp` transport and slave ID. It
does **not** make a socket connection, read a Modbus register, modify the
full inverter configuration, install a package, start a valve or authorize a
pump. An active inverter configuration or active manual run blocks editing
these passive connection settings.

The new UI panel starts with the user's reported `192.168.8.254:502` and
the `tcp` transport, but explicitly distinguishes suggested form values
from **saved** settings. After saving, the user can transfer the settings
to the full inverter setup form. That action clears `commissioned`, does
not save the full form or enable execution, and leaves existing valve and
physical safety mappings untouched.

The inverter is not installed yet. The required next architecture work is a
**physically independent garden-side safety executor** for a network
architecture with HA at home, not a WAN-based HA software watchdog.
Any proposed executor must have verified failure response for loss of WAN,
router, power and valve-control state before enabling live pumping.


## Explicit HA executor topology gate (2026-12-11)

The inverter configuration now stores `executor_topology`:
`unverified` by default, or `garden_local_ha` only if a Home Assistant
instance and its independent physical safety circuit truly operate at the
garden. This is a hardware-topology declaration, **not** an automatically
verified site-safety certificate. The user currently has HA **at home**,
so their existing topology must remain `unverified`.

Backend Pydantic configuration rejects `enabled: true` without
`executor_topology: garden_local_ha`; this applies to manual HTTP calls,
not only UI buttons. The execution adapter also checks the topology when
dispatching irrigation. The UI disables the enable button for unverified
topology and labels remote home HA unsafe for the current executor. Legacy
saved configs lacking a topology field are treated as `unverified` and
cannot stay enabled; manual migration plus a physical safety check is
required for any old installation.

The guard prevents accidental remote-HA activation but is not physical
interlocking: a configuration checkbox cannot verify actual hardware,
and the `garden_local_ha` option must never be selected without a real
site-local HA and fail-deenergize safety circuit. Future garden-side
executor support (e.g. an independent controller rather than HA) requires
a separately reviewed protocol, hardware design and commissioning tests.


## Offline safety scenario model (2026-12-11)

An explicit, **device-free** contract simulator is available via
`GET /api/irrigation/invertech/safety-simulation` and the Invertech
settings panel. The simulated event sequences cover normal stop,
WAN/Tailscale lease expiry, valve-feedback loss, independent
overpressure trip, independent dry-run trip and a nonzero motor
frequency after requested stop.

The simulation starts from a hypothetical running state and checks
that a *proposed* local executor would withdraw pump permission and
would not claim a confirmed motor stop while frequency remains nonzero.
The last case deliberately retains valve-open state and reports the
unconfirmed stop. This model does not simulate physical contact
timings, relay failures, dry-run sensor reliability, actual hydraulic
response, or OpenSprinkler's independent valve timeouts.

**No physical equipment is contacted, configured or certified.**
The endpoint has no Home Assistant network requests, Modbus writes or
relay actions. Passing a simulation is not commissioning evidence and
does not bypass `executor_topology: unverified`. A separate designed
and independently tested garden-side hardware interlock remains
mandatory; track this work in issue #92.


## Future garden-local bounded lease contract (offline model, 2026-12-11)

The new pure-Python `backend/app/irrigation_local_lease.py` defines a
**specification model**, not an operational controller. It starts with
pump permission inhibited and a latched fault. Only a hypothetical
independent local authorized reset with safe physical inputs and
confirmed zero motor frequency can clear the latch. A grant requires
a verified open valve, safe physical interlock, unique run ID,
monotonically increasing command sequence and a lease limited to
30 seconds. Renewals require the *same* run ID, a strictly newer
sequence and an unexpired lease. A local timeout or loss of physical
safety/valve feedback revokes pump permission and latches a fault.
Merely reconnecting must not restore pumping. A stop request never
asserts that the motor has actually stopped; that requires separate
fresh local zero-frequency feedback.

`GET /api/irrigation/invertech/local-lease-simulation` and the
Invertech screen demonstrate an offline grant, renewal, replay
rejection, WAN-expiry and reconnect rejection. **They never contact
HA, Waveshare, OpenSprinkler or inverter.** The 30-second limit is
a *simulation contract* for later hardware selection, not evidence
that the present irrigation system has any independent local timer.
Because the model lives in the GrowMaster backend rather than a
garden-side safety controller, it cannot provide site-local
fail-safe behavior as-is.

Physical implementation still needs a truly independent
fail-deenergize contactor/drive-enable interlock, watchdog driven
on the garden side, robust local monotonic clock, network
authentication, fixed station/pressure/run limits, pressure/flow
monitoring, hardware timeouts, inverter-compatible wiring and
on-site fault-injection commissioning. Site-local verification
must include loss of WAN/Tailscale, OpenWrt power, local controller
failure, valve state feedback and pump run-on. Until then keep
`executor_topology: unverified` and never enable pump execution.


## Operating states corrected against manual V5.0 (2026-12-24)

NASTEC Modbus manual V5.0 (22/02/2026), section 12.3, defines register 5161 as:

| State | Inverter / motor | Watchdog | Start and pressure write |
|---:|---|---|---|
| 0, 1 | OFF / stopped (1 = alarm) | abort | blocked |
| 2 | ON / stopped, standby | allowed | allowed |
| 3 | ON / stopped, no water | abort | blocked |
| 4 | ON / stopped, digital input active | allowed | allowed |
| 5 | OFF / ramp down after stop command | abort | blocked |
| 6 | ON / running | allowed | blocked |
| 7 | disabled / ramp down, alarm | abort | blocked |
| 8 | ON / ramp down to standby | allowed | blocked |
| 9 | ON / ramp down, no water | abort | blocked |
| 10 | ON / ramp down, digital input active | only with pump permission OFF | blocked |

Earlier packages allowed 2, 4 and 5 only. They would have aborted a normal run at
state 6 and latched a fault during a normal stop at state 10. State 10 with pump
permission still ON means the wired chain opened independently, so it aborts.

Executor version is now 3: an older Home Assistant package blocks dispatch and
heartbeat renewal until it is regenerated and reinstalled. The states have not
been observed on the actual inverter; compare 5161 with its display while stopped,
running and stopping during supervised commissioning.
