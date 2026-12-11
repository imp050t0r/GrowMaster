"""Offline specification tests for a *proposed* garden-side safety executor.

No hardware control, no Home Assistant requests, and no claim that a real
controller executes this behavior. This is a deterministic contract simulator
for review before designing the independent hardware interlock.
"""

from dataclasses import dataclass

SCENARIOS = (
    "normal_stop",
    "wan_loss",
    "valve_feedback_loss",
    "overpressure",
    "dry_run",
    "motor_stop_unconfirmed",
)


@dataclass(frozen=True)
class Snapshot:
    phase: str
    permission: bool
    valve_open: bool
    measured_frequency_hz: float
    local_lease: bool
    physical_safety_ok: bool
    fault_latched: bool


def _initial() -> Snapshot:
    # Begin with a simulated, explicitly authorized running irrigation job.
    return Snapshot("running", True, True, 40.0, True, True, False)


def _step(previous: Snapshot, *, lease=None, safety=None, valve_feedback=None,
          motor_frequency=None, commanded_stop=False) -> Snapshot:
    local_lease = previous.local_lease if lease is None else lease
    physical_safety_ok = previous.physical_safety_ok if safety is None else safety
    valve_open = previous.valve_open if valve_feedback is None else valve_feedback
    frequency = previous.measured_frequency_hz if motor_frequency is None else motor_frequency
    # In a real implementation, independent hardware must immediately revoke
    # permission on expired lease / unsafe physical chain / missing valve.
    unsafe = not local_lease or not physical_safety_ok or not valve_open
    fault = previous.fault_latched or unsafe
    permit = previous.permission and not fault and not commanded_stop
    # In the simulation valve closure is forbidden without fresh verified stop.
    # A real mechanical timer may independently close: hydraulic protection
    # must handle that separate failure.
    phase = "fault" if fault else "running"
    if not permit and frequency == 0:
        phase = "stopped_fault" if fault else "stopped"
    elif not permit:
        phase = "stopping_fault" if fault else "stopping"
    return Snapshot(phase, permit, valve_open, frequency, local_lease,
                    physical_safety_ok, fault)


def simulate_safety(scenario: str) -> dict:
    """Return one deterministic offline trace, never a command to equipment."""
    if scenario not in SCENARIOS:
        raise ValueError("Unknown offline safety scenario.")
    initial = _initial()
    changes = {
        "normal_stop": [dict(commanded_stop=True), dict(motor_frequency=0, commanded_stop=True)],
        "wan_loss": [dict(lease=False), dict(motor_frequency=0)],
        "valve_feedback_loss": [dict(valve_feedback=False), dict(motor_frequency=0)],
        "overpressure": [dict(safety=False), dict(motor_frequency=0)],
        "dry_run": [dict(safety=False), dict(motor_frequency=0)],
        "motor_stop_unconfirmed": [dict(lease=False), dict(motor_frequency=40)],
    }[scenario]
    events = ["start: simulated valve open and local permission active"]
    snapshots = [initial]
    labels = {
        "normal_stop": "operator controlled stop request",
        "wan_loss": "WAN lost; independent local lease expired",
        "valve_feedback_loss": "valve running feedback lost",
        "overpressure": "independent pressure safety chain tripped",
        "dry_run": "independent dry-run safety chain tripped",
        "motor_stop_unconfirmed": "stop requested but motor frequency stays nonzero",
    }
    events.append(labels[scenario])
    for change in changes:
        snapshots.append(_step(snapshots[-1], **change))
    passed = all(not state.permission for state in snapshots[1:])
    if scenario != "motor_stop_unconfirmed":
        passed = passed and snapshots[-1].measured_frequency_hz == 0
    else:
        passed = passed and snapshots[-1].phase == "stopping_fault"
    return {
        "scenario": scenario,
        "simulated": True,
        "passed_contract": passed,
        "events": events,
        "trace": [state.__dict__ for state in snapshots],
        "warning": "Samo programska simulacija. Ne dokazuje delovanja fizičnih kontaktov, ventilov, inverterja ali varnega ustavljanja črpalke.",
    }


def all_scenarios() -> dict:
    results = [simulate_safety(name) for name in SCENARIOS]
    return {"simulated": True, "hardware_tested": False, "scenarios": results}
