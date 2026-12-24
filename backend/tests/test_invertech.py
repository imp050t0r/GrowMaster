from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from pydantic import ValidationError

from app.invertech import Config, REGISTERS, decode, fingerprint, submit_one, telemetry
from app.invertech_package import ha_package


@pytest.fixture
def config():
    return Config(enabled=True, commissioned=True, executor_topology="garden_local_ha", gateway_host="192.168.10.20",
        pump_enable_entity="switch.pump_permission", safety_ready_entity="binary_sensor.wired_safety",
        controller_entities=["switch.controller"], max_pressure_bar=3.0,
        stations={"switch.bed_1": {"running_entity": "binary_sensor.bed_1_running",
                                  "pressure_bar": 2.5, "max_run_seconds": 3600}})


def ha_states(config, now):
    raw = {1052: 25, 5152: 0, 5153: 25, 5155: 0, 5156: 0, 5157: 0,
           5161: 4, 5162: 0, 5213: 0}
    states = {f"sensor.growmaster_invertech_{r}": str(v) for r, v in raw.items()}
    states.update({"binary_sensor.growmaster_invertech_eeprom": "off",
        "script.growmaster_invertech_run": "off", "script.growmaster_invertech_stop": "off",
        "script.growmaster_invertech_abort": "off", "input_boolean.growmaster_invertech_fault": "off",
        config.pump_enable_entity: "off", config.safety_ready_entity: "on",
        "sensor.growmaster_invertech_configuration": fingerprint(config)})
    states.update({s.running_entity: "off" for s in config.stations.values()})
    return [{"entity_id": k, "state": v, "last_reported": now.isoformat()} for k, v in states.items()]


def readiness(seconds=120, station="switch.bed_1"):
    return {"rows": [{"mode": "soil_sensor", "ready": True, "decision": "irrigate",
        "action": {"action": "opensprinkler.run", "data": {"entity_id": station, "run_seconds": seconds}}}]}


def test_register_scaling_and_high_alarm_word():
    raw = {1052: 25, 5152: 24, 5153: 25, 5155: 37, 5156: 500, 5157: 11,
           5161: 5, 5162: 1 << 12, 5213: 1}
    value = decode(raw)
    assert value["pressure_bar"] == 2.4
    assert value["current_a"] == 3.7
    assert value["frequency_hz"] == 50
    assert value["power_w"] == 1100
    assert value["alarm_bits"] == (1 << 16) | (1 << 12)


@pytest.mark.parametrize("register,value", [(5161, 11), (5155, 2681), (5152, 10000), (5162, -1), (5157, True)])
def test_invalid_registers_rejected(register, value):
    raw = dict.fromkeys(REGISTERS, 0)
    raw[register] = value
    with pytest.raises(ValueError):
        decode(raw)


@pytest.mark.parametrize("state,allowed", [(0, False), (1, False), (2, True), (3, False), (4, True), (5, False), (6, False), (7, False), (8, False), (9, False), (10, False)])
def test_ram_writes_require_inverter_on_without_fault(config, state, allowed):
    now = datetime.now(timezone.utc)
    states = ha_states(config, now)
    next(e for e in states if e["entity_id"].endswith("_5161"))["state"] = str(state)
    assert telemetry(states, now)["ram_write_allowed"] is allowed


@pytest.mark.parametrize("bad", ["unknown", "unavailable", "NaN", "Infinity", "3.5", "-1", "65536"])
def test_bad_telemetry_rejected(config, bad):
    now = datetime.now(timezone.utc)
    states = ha_states(config, now)
    states[0]["state"] = bad
    with pytest.raises((ValueError, ArithmeticError)):
        telemetry(states, now)


@pytest.mark.parametrize("age", [21, -1])
def test_stale_and_future_telemetry_rejected(config, age):
    now = datetime.now(timezone.utc)
    states = ha_states(config, now)
    states[0]["last_reported"] = (now - timedelta(seconds=age)).isoformat()
    with pytest.raises(ValueError):
        telemetry(states, now)


def test_eeprom_enabled_blocks_writes(config):
    now = datetime.now(timezone.utc)
    states = ha_states(config, now)
    next(e for e in states if e["entity_id"].endswith("_eeprom"))["state"] = "on"
    assert not telemetry(states, now)["ram_write_allowed"]


@pytest.mark.parametrize("failure", [None, "timeout", "http"])
def test_submit_persists_intent_and_never_retries_uncertain_command(config, failure):
    now = datetime.now(timezone.utc)
    runs, calls, saved = {}, [], []
    def request(req):
        if req.method == "GET":
            return httpx.Response(200, json=ha_states(config, now))
        assert runs["switch.bed_1"]["status"] == "pending"
        assert saved == ["pending"]
        calls.append(json.loads(req.content))
        if failure == "timeout":
            raise httpx.ReadTimeout("uncertain", request=req)
        return httpx.Response(500 if failure else 200, json=[])
    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        persist = lambda: saved.append(runs["switch.bed_1"]["status"])
        first = submit_one(config, readiness(), runs, persist, client, "http://ha", {}, now)
        second = submit_one(config, readiness(), runs, persist, client, "http://ha", {}, now)
    assert first["status"] == ("uncertain" if failure else "submitted")
    assert second["status"] == "no_irrigation"
    assert len(calls) == 1
    assert calls[0]["variables"]["pressure_raw"] == 25
    assert calls[0]["variables"]["expires_at"] == now.timestamp() + 15


@pytest.mark.parametrize("entity,state", [
    ("sensor.growmaster_invertech_configuration", "wrong-package"),
    ("input_boolean.growmaster_invertech_fault", "on"),
    ("script.growmaster_invertech_run", "on"),
    ("switch.pump_permission", "on"),
    ("binary_sensor.wired_safety", "off"),
    ("binary_sensor.bed_1_running", "unavailable"),
    ("sensor.growmaster_invertech_5213", "1"),
    ("sensor.growmaster_invertech_5156", "100"),
])
def test_unsafe_or_busy_local_executor_never_receives_job(config, entity, state):
    now = datetime.now(timezone.utc)
    states = ha_states(config, now)
    next(e for e in states if e["entity_id"] == entity)["state"] = state
    def request(req):
        assert req.method == "GET"
        return httpx.Response(200, json=states)
    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        result = submit_one(config, readiness(), {}, lambda: pytest.fail("must not persist"), client, "http://ha", {}, now)
    assert result["status"] == "blocked"


@pytest.mark.parametrize("seconds", [True, 1, 29, 3601, 120.5])
def test_duration_bounds(config, seconds):
    now = datetime.now(timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=ha_states(config, now)))) as client:
        result = submit_one(config, readiness(seconds), {}, lambda: pytest.fail("must not persist"), client, "http://ha", {}, now)
    assert result["status"] == "blocked"


def test_supports_100_stations_but_submits_only_one(config):
    settings = config.model_dump()
    settings["stations"] = {f"switch.bed_{i}": {"running_entity": f"binary_sensor.bed_{i}",
        "pressure_bar": 2, "max_run_seconds": 3600} for i in range(100)}
    config = Config.model_validate(settings)
    now = datetime.now(timezone.utc)
    sent = []
    def request(req):
        if req.method == "GET":
            return httpx.Response(200, json=ha_states(config, now))
        sent.append(req)
        return httpx.Response(200, json=[])
    rows = sum((readiness(station=s)["rows"] for s in config.stations), [])
    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        result = submit_one(config, {"rows": rows}, {}, lambda: None, client, "http://ha", {}, now)
    assert result["started"] == 1 and len(sent) == 1
    settings["stations"]["switch.extra"] = settings["stations"]["switch.bed_0"]
    with pytest.raises(ValidationError):
        Config.model_validate(settings)


def test_enabled_requires_commissioning_and_pressure_limit(config):
    with pytest.raises(ValidationError):
        Config.model_validate({**config.model_dump(), "commissioned": False})
    with pytest.raises(ValidationError):
        Config.model_validate({**config.model_dump(), "max_pressure_bar": 2})


def walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from walk(item)
    if isinstance(value, list):
        for item in value:
            yield from walk(item)


def test_package_wire_addresses_and_only_ram_setpoint_write(config):
    package = ha_package(config)
    hub = package["modbus"][0]
    assert {s["address"] for s in hub["sensors"]} == {r - 1 for r in REGISTERS}
    assert hub["binary_sensors"][0]["address"] == 4033
    writes = [v for v in walk(package) if isinstance(v, dict) and v.get("action", "").startswith("modbus.write")]
    assert len(writes) == 1 and writes[0]["data"]["address"] == 1051
    assert package["input_boolean"]["growmaster_invertech_fault"]["initial"] is True
    assert package["script"]["growmaster_invertech_run"]["mode"] == "single"
    assert package["template"][0]["sensor"][0]["state"] == fingerprint(config)


def test_stop_requires_new_zero_frequency_before_closing_valves(config):
    steps = ha_package(config)["script"]["growmaster_invertech_stop"]["sequence"]
    assert steps[1]["action"] == "switch.turn_off"
    assert "stop_requested_at" in steps[2]["wait_template"]
    assert steps[2]["continue_on_timeout"] is False
    assert steps[3]["action"] == "opensprinkler.stop"


def test_no_fallback_to_start_stop_or_polarity_on_failure(config):
    package = ha_package(config)
    abort = package["script"]["growmaster_invertech_abort"]["sequence"]
    assert abort[0]["action"] == "input_boolean.turn_on"
    assert abort[1]["action"] == "script.turn_off"
    assert abort[2]["action"] == "script.growmaster_invertech_stop"
    assert len(package["automation"]) == 2


def test_config_and_package_api_are_offline_and_disabled_by_default(config, monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    app = FastAPI()
    app.include_router(routes.router)
    def forbidden(*args, **kwargs):
        pytest.fail("Configuration must not access hardware")
    monkeypatch.setattr(routes.httpx, "Client", forbidden)
    with TestClient(app) as client:
        assert client.get("/api/irrigation/invertech/config").json() is None
        assert client.get("/api/irrigation/invertech/ha-package").status_code == 409
        settings = config.model_dump(exclude={"enabled", "commissioned"})
        saved = client.put("/api/irrigation/invertech/config", json=settings)
        assert saved.status_code == 200 and saved.json()["enabled"] is False
        package = client.get("/api/irrigation/invertech/ha-package")
        assert package.status_code == 200 and package.json()["modbus"][0]["host"] == config.gateway_host


def test_automatic_tick_routes_existing_wh51_decision_to_local_executor(config, monkeypatch, tmp_path):
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    routes._write_automatic_state({"enabled": True, "run_after_local_time": "00:00", "runs": {}, "invertech": config.model_dump()})
    monkeypatch.setattr(routes, "daily_readiness", lambda *args: readiness())
    monkeypatch.setattr(routes, "home_assistant_config", lambda: ("http://ha", "test"))
    calls = []
    def request(req):
        if req.method == "GET":
            return httpx.Response(200, json=ha_states(config, datetime.now(timezone.utc) - timedelta(seconds=1)))
        calls.append(str(req.url))
        return httpx.Response(200, json=[])
    original = httpx.Client
    monkeypatch.setattr(routes.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(request), **kw))
    assert routes.automatic_irrigation_tick(None)["status"] == "submitted"
    assert routes.automatic_irrigation_tick(None)["status"] == "no_irrigation"
    assert calls == ["http://ha/api/services/script/turn_on"]


@pytest.mark.parametrize("enabled,matching,expected", [(True, True, 1), (False, True, 0), (True, False, 0)])
def test_heartbeat_stops_when_disabled_or_local_package_differs(config, monkeypatch, tmp_path, enabled, matching, expected):
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    routes._write_automatic_state({"enabled": enabled, "runs": {}, "invertech": config.model_dump()})
    monkeypatch.setattr(routes, "home_assistant_config", lambda: ("http://ha", "test"))
    posts = []
    def request(req):
        if req.method == "GET":
            return httpx.Response(200, json={"state": fingerprint(config) if matching else "old"})
        posts.append(json.loads(req.content))
        return httpx.Response(200, json=[])
    original = httpx.Client
    monkeypatch.setattr(routes.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(request), **kw))
    routes._invertech_heartbeat_safely()
    assert len(posts) == expected


def test_gateway_can_be_configured_before_hardware_without_enabling_irrigation(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        assert client.get("/api/irrigation/invertech/gateway").json() is None
        payload = {"gateway_host": "192.168.8.254", "gateway_port": 502,
                   "transport": "tcp", "slave": 1}
        response = client.put("/api/irrigation/invertech/gateway", json=payload)
        assert response.status_code == 200 and response.json() == payload
        assert client.get("/api/irrigation/invertech/gateway").json() == payload
        assert client.get("/api/irrigation/invertech/config").json() is None
        assert client.get("/api/irrigation/automatic-irrigation").json()["enabled"] is False
        assert client.put("/api/irrigation/invertech/gateway", json={
            **payload, "gateway_port": 0}).status_code == 422


def test_gateway_setup_cannot_change_active_inverter_or_manual_session(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    app = FastAPI()
    app.include_router(routes.router)
    payload = {"gateway_host": "192.168.8.254", "gateway_port": 502,
               "transport": "tcp", "slave": 1}
    with TestClient(app) as client:
        routes._write_automatic_state({"invertech": {"enabled": True}})
        assert client.put("/api/irrigation/invertech/gateway", json=payload).status_code == 409
        routes._write_automatic_state({"manual": {"active": True}})
        assert client.put("/api/irrigation/invertech/gateway", json=payload).status_code == 409


def test_remote_home_ha_cannot_arm_invertech_even_when_commissioned(config):
    settings = config.model_dump()
    settings["executor_topology"] = "unverified"
    with pytest.raises(ValidationError, match="lokalno na vrtu"):
        Config.model_validate(settings)
    settings["enabled"] = False
    assert Config.model_validate(settings).executor_topology == "unverified"


def test_legacy_config_without_executor_topology_is_locked_by_default(config):
    settings = config.model_dump()
    settings["enabled"] = True
    settings.pop("executor_topology")
    # Legacy settings must load (to close an open manual session), but never armed.
    loaded = Config.model_validate(settings)
    assert loaded.enabled is False
    assert loaded.executor_topology == "unverified"
    assert settings["enabled"] is True  # Validation does not mutate the saved state.
    assert submit_one(loaded, {}, {}, None, None, None, None, None)["status"] == "blocked"
    # An explicitly unverified topology is still rejected when enabled.
    with pytest.raises(ValidationError):
        Config.model_validate({**settings, "executor_topology": "unverified"})



@pytest.mark.parametrize("topology", [None, "unverified"])
def test_legacy_or_home_ha_invertech_never_runs_automatic_tick(config, monkeypatch, tmp_path, topology):
    from app import irrigation_routes as routes
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    setting = config.model_dump()
    if topology is None:
        setting.pop("executor_topology")
    else:
        setting["executor_topology"] = topology
    routes._write_automatic_state({"enabled": True, "run_after_local_time": "00:00",
                                   "runs": {}, "invertech": setting})
    def forbidden(*args, **kwargs):
        pytest.fail("No readiness calculation or network request before remote HA safety block")
    monkeypatch.setattr(routes, "daily_readiness", forbidden)
    monkeypatch.setattr(routes.httpx, "Client", forbidden)
    result = routes.automatic_irrigation_tick(None)
    assert result["status"] == "blocked"
    assert result["started"] == 0
