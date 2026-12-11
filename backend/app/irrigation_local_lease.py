"""Offline contract for a future independent garden-side pump-permission executor.

This pure state machine is NOT wired to any hardware, HA integration or pump
controller. It specifies monotonic command ordering, bounded local leases and
fail-closed recovery. The real independent safety relay must not rely on this
Python model running at home.
"""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class LocalLease:
    """One hypothetical local pump-permission channel, initially inhibited."""
    run_id: str | None = None
    sequence: int = -1
    deadline_ms: int = 0
    last_now_ms: int = 0
    permission: bool = False
    fault_latched: bool = True
    motor_stop_confirmed: bool = False


MAX_LEASE_MS = 30_000


def _valid_clock(now_ms: int) -> bool:
    return type(now_ms) is int and now_ms >= 0


def _valid_sequence(sequence: int) -> bool:
    return type(sequence) is int and sequence >= 0


def _check_inputs(now_ms: int, sequence: int) -> None:
    if not _valid_clock(now_ms) or not _valid_sequence(sequence):
        raise ValueError("Invalid monotonic clock or sequence.")


def fault(state: LocalLease) -> LocalLease:
    """Any fault revokes permission immediately; restart also begins latched."""
    return replace(state, permission=False, fault_latched=True,
                   motor_stop_confirmed=False)


def reset(state: LocalLease, *, local_authorized: bool, physical_safe: bool,
          stopped_frequency_verified: bool) -> LocalLease:
    """Model a physical, on-site acknowledgement while all outputs are OFF.

    An HA boolean, remote acknowledgement or elapsed timer must never stand in
    for independent site authorization and observed motor stop.
    """
    if not all(type(v) is bool for v in
               (local_authorized, physical_safe, stopped_frequency_verified)):
        raise ValueError("Reset inputs must be booleans.")
    if state.permission or not (local_authorized and physical_safe and stopped_frequency_verified):
        raise ValueError("Local manual reset and independently observed motor stop required.")
    return replace(state, run_id=None, deadline_ms=0, fault_latched=False,
                   motor_stop_confirmed=True)


def grant(state: LocalLease, *, run_id: str, sequence: int, now_ms: int,
          lease_ms: int, valve_verified_open: bool,
          physical_safe: bool) -> LocalLease:
    """Accept an initial bounded lease only after local physical checks.

    A real executor MUST additionally validate a locally authenticated command,
    fixed allowed station/pressure/duration, and the independent interlock.
    """
    _check_inputs(now_ms, sequence)
    if type(lease_ms) is not int or not 1 <= lease_ms <= MAX_LEASE_MS:
        raise ValueError("Lease duration exceeds local maximum.")
    if type(run_id) is not str or not run_id or len(run_id) > 128:
        raise ValueError("Invalid run identity.")
    if type(valve_verified_open) is not bool or type(physical_safe) is not bool:
        raise ValueError("Safety inputs must be booleans.")
    if now_ms < state.last_now_ms:
        raise ValueError("Local monotonic clock must not move backward.")
    if state.fault_latched or state.permission or not valve_verified_open or not physical_safe:
        raise ValueError("Local safety preconditions not met.")
    if sequence <= state.sequence:
        raise ValueError("Replay or out-of-order command.")
    return replace(state, run_id=run_id, sequence=sequence, last_now_ms=now_ms,
                   deadline_ms=now_ms + lease_ms, permission=True,
                   motor_stop_confirmed=False)


def renew(state: LocalLease, *, run_id: str, sequence: int, now_ms: int,
          lease_ms: int, valve_verified_open: bool,
          physical_safe: bool) -> LocalLease:
    """Renew only the same active run and a strictly newer command sequence."""
    _check_inputs(now_ms, sequence)
    if type(lease_ms) is not int or not 1 <= lease_ms <= MAX_LEASE_MS:
        raise ValueError("Lease duration exceeds local maximum.")
    if type(valve_verified_open) is not bool or type(physical_safe) is not bool:
        raise ValueError("Safety inputs must be booleans.")
    if now_ms < state.last_now_ms:
        raise ValueError("Local monotonic clock must not move backward.")
    if not state.permission or state.fault_latched or state.run_id != run_id:
        raise ValueError("No matching active local run.")
    if sequence <= state.sequence:
        raise ValueError("Replay or out-of-order command.")
    if now_ms >= state.deadline_ms:
        raise ValueError("Expired permission cannot be renewed.")
    if not valve_verified_open or not physical_safe:
        raise ValueError("Local safety preconditions not met.")
    return replace(state, sequence=sequence, last_now_ms=now_ms, deadline_ms=now_ms + lease_ms)


def tick(state: LocalLease, *, now_ms: int, valve_verified_open: bool,
         physical_safe: bool) -> LocalLease:
    """Independent local timeout/fault input: never assumes safe WAN delivery."""
    if not _valid_clock(now_ms) or type(valve_verified_open) is not bool or type(physical_safe) is not bool:
        raise ValueError("Invalid clock or physical feedback.")
    if now_ms < state.last_now_ms:
        return fault(state)
    current = replace(state, last_now_ms=now_ms)
    if current.permission and (now_ms >= current.deadline_ms or not physical_safe or not valve_verified_open):
        return fault(current)
    return current


def request_stop(state: LocalLease) -> LocalLease:
    """Revoke permission, but motor/valve motion remains unconfirmed."""
    return fault(state)


def confirm_motor_stopped(state: LocalLease, *, observed_zero_frequency: bool) -> LocalLease:
    """Only explicit simulated measurement may confirm stop, never a timer."""
    if type(observed_zero_frequency) is not bool:
        raise ValueError("Motor feedback must be a boolean.")
    if state.permission or not observed_zero_frequency:
        raise ValueError("Cannot confirm motor stopped.")
    return replace(state, motor_stop_confirmed=True)


def offline_demo() -> dict:
    """Deterministic example of link loss and replay blocking, no device access."""
    events = []
    state = LocalLease()
    events.append({"event": "power_on", "permission": state.permission,
                   "fault_latched": state.fault_latched})
    state = reset(state, local_authorized=True, physical_safe=True,
                  stopped_frequency_verified=True)
    state = grant(state, run_id="offline-demo", sequence=1, now_ms=1000,
                  lease_ms=10000, valve_verified_open=True, physical_safe=True)
    events.append({"event": "lease_granted", "permission": state.permission,
                   "deadline_ms": state.deadline_ms})
    state = renew(state, run_id="offline-demo", sequence=2, now_ms=5000,
                  lease_ms=10000, valve_verified_open=True, physical_safe=True)
    events.append({"event": "renewed", "deadline_ms": state.deadline_ms})
    replay_blocked = False
    try:
        renew(state, run_id="offline-demo", sequence=2, now_ms=6000,
              lease_ms=10000, valve_verified_open=True, physical_safe=True)
    except ValueError:
        replay_blocked = True
    events.append({"event": "replay_rejected", "replay_blocked": replay_blocked})
    state = tick(state, now_ms=15000, valve_verified_open=True, physical_safe=True)
    events.append({"event": "lease_expired", "permission": state.permission,
                   "fault_latched": state.fault_latched,
                   "motor_stop_confirmed": state.motor_stop_confirmed})
    reconnect_blocked = False
    try:
        renew(state, run_id="offline-demo", sequence=3, now_ms=15001,
              lease_ms=10000, valve_verified_open=True, physical_safe=True)
    except ValueError:
        reconnect_blocked = True
    events.append({"event": "reconnect_rejected", "reconnect_blocked": reconnect_blocked})
    return {"simulation_only": True, "hardware_tested": False,
            "passed_contract": replay_blocked and reconnect_blocked
                and not state.permission and state.fault_latched
                and not state.motor_stop_confirmed,
            "events": events,
            "warning": "Samo model lokalnega dovoljenja. Nobenega releja, črpalke ali fizične varnostne verige ni preizkusil."}
