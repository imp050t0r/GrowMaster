"""Pure local-lease protocol tests. No HA, router or actuator calls."""
import pytest
from app.irrigation_local_lease import (
    LocalLease, MAX_LEASE_MS, reset, grant, renew, tick, request_stop,
    confirm_motor_stopped, offline_demo,
)


def ready() -> LocalLease:
    return reset(LocalLease(), local_authorized=True, physical_safe=True,
                 stopped_frequency_verified=True)


def started() -> LocalLease:
    return grant(ready(), run_id="bed-1-run", sequence=1, now_ms=1000,
                 lease_ms=10000, valve_verified_open=True, physical_safe=True)


def test_power_on_fail_closed_and_remote_reset_not_sufficient():
    boot = LocalLease()
    assert boot.fault_latched and not boot.permission
    with pytest.raises(ValueError):
        grant(boot, run_id="run", sequence=1, now_ms=0, lease_ms=10000,
              valve_verified_open=True, physical_safe=True)
    for kwargs in (
        {"local_authorized": False, "physical_safe": True, "stopped_frequency_verified": True},
        {"local_authorized": True, "physical_safe": False, "stopped_frequency_verified": True},
        {"local_authorized": True, "physical_safe": True, "stopped_frequency_verified": False},
    ):
        with pytest.raises(ValueError):
            reset(boot, **kwargs)
    assert ready().fault_latched is False


def test_grant_requires_verified_open_valve_physical_safety_and_bounded_lease():
    for kwargs in (
        {"valve_verified_open": False},
        {"physical_safe": False},
        {"lease_ms": 0},
        {"lease_ms": MAX_LEASE_MS + 1},
        {"lease_ms": 100.5},
        {"run_id": ""},
        {"sequence": -1},
        {"now_ms": -1},
    ):
        params = dict(run_id="run", sequence=1, now_ms=0, lease_ms=10000,
                      valve_verified_open=True, physical_safe=True)
        params.update(kwargs)
        with pytest.raises(ValueError):
            grant(ready(), **params)
    assert started().permission is True


def test_lease_expiry_revokes_permission_and_latches_error():
    state = started()
    assert tick(state, now_ms=10999, valve_verified_open=True, physical_safe=True).permission
    expired = tick(state, now_ms=11000, valve_verified_open=True, physical_safe=True)
    assert not expired.permission and expired.fault_latched
    assert not expired.motor_stop_confirmed
    with pytest.raises(ValueError):
        renew(expired, run_id="bed-1-run", sequence=2, now_ms=11001,
              lease_ms=10000, valve_verified_open=True, physical_safe=True)


def test_replay_wrong_run_and_expired_renewal_are_rejected():
    state = started()
    params = dict(run_id="bed-1-run", sequence=2, now_ms=5000, lease_ms=10000,
                  valve_verified_open=True, physical_safe=True)
    for changes in ({"sequence": 1}, {"run_id": "bed-2-run"},
                    {"now_ms": 11000}, {"physical_safe": False},
                    {"valve_verified_open": False}):
        with pytest.raises(ValueError):
            renew(state, **{**params, **changes})
    state = renew(state, **params)
    assert state.deadline_ms == 15000
    with pytest.raises(ValueError):
        renew(state, **params)


@pytest.mark.parametrize("changes", [
    {"valve_verified_open": False},
    {"physical_safe": False},
    {"now_ms": 11000},
])
def test_local_faults_withdraw_permission(changes):
    params = dict(now_ms=5000, valve_verified_open=True, physical_safe=True)
    assert tick(started(), **{**params, **changes}).fault_latched


def test_stop_request_does_not_claim_confirmed_motor_stop():
    stopped = request_stop(started())
    assert not stopped.permission and stopped.fault_latched
    assert not stopped.motor_stop_confirmed
    with pytest.raises(ValueError):
        confirm_motor_stopped(stopped, observed_zero_frequency=False)
    confirmed = confirm_motor_stopped(stopped, observed_zero_frequency=True)
    assert confirmed.motor_stop_confirmed
    assert not confirmed.permission


def test_demo_is_offline_and_rejects_reconnect_replay():
    demo = offline_demo()
    assert demo["simulation_only"] and not demo["hardware_tested"]
    assert demo["passed_contract"]
    assert next(e for e in demo["events"] if e["event"] == "replay_rejected")["replay_blocked"]
    assert next(e for e in demo["events"] if e["event"] == "reconnect_rejected")["reconnect_blocked"]
    assert "model" in demo["warning"].lower()


def test_local_lease_demo_api_never_contacts_devices(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import irrigation_routes as routes

    def forbidden(*args, **kwargs):
        raise AssertionError("A local-lease simulation must not access the network.")

    monkeypatch.setattr(routes.httpx, "Client", forbidden)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        response = client.get("/api/irrigation/invertech/local-lease-simulation")
        assert response.status_code == 200
        assert response.json()["passed_contract"]
        assert response.json()["hardware_tested"] is False


def test_local_clock_regression_fails_closed():
    state = started()
    advanced = tick(state, now_ms=6000, valve_verified_open=True, physical_safe=True)
    assert advanced.permission and advanced.last_now_ms == 6000
    regressed = tick(advanced, now_ms=5999, valve_verified_open=True, physical_safe=True)
    assert regressed.fault_latched and not regressed.permission
    with pytest.raises(ValueError, match="clock"):
        renew(advanced, run_id="bed-1-run", sequence=2, now_ms=5000,
              lease_ms=10000, valve_verified_open=True, physical_safe=True)
