"""Offline safety contract: no hardware effects or misleading commissioning."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.irrigation_safety_simulator import SCENARIOS, all_scenarios, simulate_safety
from app.irrigation_routes import router


def test_all_offline_cases_revoke_permission_and_show_no_hardware_test():
    result = all_scenarios()
    assert result["simulated"] is True
    assert result["hardware_tested"] is False
    assert {item["scenario"] for item in result["scenarios"]} == set(SCENARIOS)
    for case in result["scenarios"]:
        assert case["passed_contract"]
        assert case["trace"][0]["permission"] is True
        assert all(not state["permission"] for state in case["trace"][1:])
        assert case["warning"].startswith("Samo programska simulacija.")


def test_motor_feedback_missing_does_not_assert_confirmed_stop():
    result = simulate_safety("motor_stop_unconfirmed")
    last = result["trace"][-1]
    assert last["phase"] == "stopping_fault"
    assert last["measured_frequency_hz"] == 40
    assert last["valve_open"] is True
    assert last["permission"] is False


def test_endpoint_is_pure_and_does_not_need_home_assistant(monkeypatch):
    from app import irrigation_routes as routes

    def forbidden(*args, **kwargs):
        raise AssertionError("Offline simulation must never contact devices.")

    monkeypatch.setattr(routes.httpx, "Client", forbidden)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        result = client.get("/api/irrigation/invertech/safety-simulation")
        assert result.status_code == 200
        assert result.json()["hardware_tested"] is False
        assert len(result.json()["scenarios"]) == 6
