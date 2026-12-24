"""Exercise actual generated HA expressions without accessing HA or hardware."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from test_invertech import config, ha_states, walk
from app.invertech_package import ha_package


class States(dict):
    def __call__(self, entity):
        return self[entity].state if entity in self else "unknown"

    def __getattr__(self, domain):
        return SimpleNamespace(**{key.split(".", 1)[1]: value for key, value in self.items() if key.startswith(domain + ".")})


@pytest.fixture
def context(config):
    now = datetime.now(timezone.utc)
    states = States({e["entity_id"]: SimpleNamespace(state=e["state"], last_reported=now)
                     for e in ha_states(config, now)})
    states["input_datetime.growmaster_invertech_heartbeat"] = SimpleNamespace(state=now.isoformat(), last_reported=now)
    def timestamp(value, default=None):
        try:
            return (value if isinstance(value, datetime) else datetime.fromisoformat(value)).timestamp()
        except (ValueError, TypeError):
            return default
    env = NativeEnvironment(undefined=StrictUndefined)
    env.globals.update(states=states, now=lambda: now, as_timestamp=timestamp,
        is_state=lambda entity, value: states(entity) == value,
        expand=lambda entities: [states[e] for e in entities if e in states])
    return now, states, env


def health(config):
    return ha_package(config)["automation"][0]["actions"][0]["if"][0]["value_template"]


def test_all_generated_expressions_parse(config, context):
    _, _, env = context
    for value in walk(ha_package(config)):
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            env.parse(value)


@pytest.mark.parametrize("entity,value", [
    ("sensor.growmaster_invertech_5161", "0"),
    ("sensor.growmaster_invertech_5161", "3"),
    ("sensor.growmaster_invertech_5161", "1"),
    ("sensor.growmaster_invertech_5161", "5"),
    ("sensor.growmaster_invertech_5161", "7"),
    ("sensor.growmaster_invertech_5161", "9"),
    ("sensor.growmaster_invertech_5162", "4096"),
    ("sensor.growmaster_invertech_5213", "1"),
    ("sensor.growmaster_invertech_5152", "31"),
    ("sensor.growmaster_invertech_5152", "unavailable"),
    ("binary_sensor.growmaster_invertech_eeprom", "on"),
    ("binary_sensor.wired_safety", "off"),
    ("input_boolean.growmaster_invertech_fault", "on"),
])
def test_local_faults_revoke_permission(config, context, entity, value):
    _, states, env = context
    template = env.from_string(health(config))
    assert template.render() is True
    states[entity].state = value
    assert template.render() is False


@pytest.mark.parametrize("state", ["2", "4", "6", "8"])
@pytest.mark.parametrize("permission", ["on", "off"])
def test_normal_operation_does_not_trip_watchdog(config, context, state, permission):
    _, states, env = context
    states["sensor.growmaster_invertech_5161"].state = state
    states[config.pump_enable_entity].state = permission
    assert env.from_string(health(config)).render() is True


def test_digital_input_ramp_down_is_normal_only_after_permission_removed(config, context):
    _, states, env = context
    template = env.from_string(health(config))
    states["sensor.growmaster_invertech_5161"].state = "10"
    assert template.render() is True
    states[config.pump_enable_entity].state = "on"
    assert template.render() is False


def test_full_run_and_stop_cycle_keeps_watchdog_satisfied(config, context):
    _, states, env = context
    checks = [env.from_string(c["value_template"])
              for c in ha_package(config)["automation"][0]["actions"][0]["if"]]
    states["script.growmaster_invertech_run"].state = "on"
    states["binary_sensor.bed_1_running"].state = "on"
    for permission, state, frequency in [("off", "4", "0"), ("on", "4", "0"), ("on", "6", "450"),
            ("on", "8", "200"), ("on", "2", "0"), ("on", "6", "450"), ("off", "6", "450"),
            ("off", "10", "200"), ("off", "4", "0")]:
        states[config.pump_enable_entity].state = permission
        states["sensor.growmaster_invertech_5161"].state = state
        states["sensor.growmaster_invertech_5156"].state = frequency
        assert all(t.render() for t in checks), (permission, state)


@pytest.mark.parametrize("state,allowed", [("2", True), ("4", True), ("5", False), ("6", False), ("8", False), ("10", False)])
def test_start_and_pressure_write_require_stopped_inverter(config, context, state, allowed):
    _, states, env = context
    steps = ha_package(config)["script"]["growmaster_invertech_run"]["sequence"]
    ready = [s["value_template"] for s in steps if "growmaster_invertech_heartbeat" in s.get("value_template", "")]
    assert len(ready) == 3  # Before the write, before the valve, before pump permission.
    states["sensor.growmaster_invertech_5161"].state = state
    assert [env.from_string(t).render() for t in ready] == [allowed] * 3


@pytest.mark.parametrize("offset", [-31, 1])
def test_disconnection_or_future_heartbeat_aborts(config, context, offset):
    now, states, env = context
    states["input_datetime.growmaster_invertech_heartbeat"].state = (now + timedelta(seconds=offset)).isoformat()
    assert env.from_string(health(config)).render() is False


def test_stale_unchanged_measurement_aborts(config, context):
    now, states, env = context
    states["sensor.growmaster_invertech_5152"].last_reported = now - timedelta(seconds=21)
    assert env.from_string(health(config)).render() is False


def test_missing_entity_aborts_without_template_error(config, context):
    _, states, env = context
    states["sensor.growmaster_invertech_5152"] = None
    # HA's states lookup returns None for a missing entity.
    assert env.from_string(health(config)).render() is False


def test_stopped_confirmation_must_be_after_stop_command(config, context):
    now, states, env = context
    template = ha_package(config)["script"]["growmaster_invertech_stop"]["sequence"][2]["wait_template"]
    assert env.from_string(template).render(stop_requested_at=now.timestamp()) is False
    assert env.from_string(template).render(stop_requested_at=now.timestamp() - 1) is True
    states["sensor.growmaster_invertech_5156"].state = "200"
    assert env.from_string(template).render(stop_requested_at=now.timestamp() - 1) is False


def test_watchdog_catches_failed_script_and_lost_valve(config, context):
    _, states, env = context
    watchdog = ha_package(config)["automation"][0]
    active = env.from_string(watchdog["conditions"][0]["value_template"])
    checks = [env.from_string(c["value_template"]) for c in watchdog["actions"][0]["if"]]
    assert active.render() is False
    states[config.pump_enable_entity].state = "on"
    assert active.render() is True
    assert not all(t.render() for t in checks)
    states["script.growmaster_invertech_run"].state = "on"
    assert not all(t.render() for t in checks)
    states["binary_sensor.bed_1_running"].state = "on"
    assert all(t.render() for t in checks)


@pytest.mark.parametrize("changes", [{"run_seconds": 1}, {"run_seconds": 3601}, {"pressure_raw": 30}, {"station": "switch.unmapped"}, {"expired": True}])
def test_local_executor_rejects_modified_or_delayed_job(config, context, changes):
    now, _, env = context
    steps = ha_package(config)["script"]["growmaster_invertech_run"]["sequence"]
    values = {"limits": steps[0]["variables"]["limits"], "station": "switch.bed_1", "run_seconds": 120,
              "pressure_raw": 25, "expires_at": now.timestamp() + 10}
    template = env.from_string(steps[1]["value_template"])
    assert template.render(**values) is True
    if changes.get("expired"):
        changes = {"expires_at": now.timestamp() - 1}
    assert template.render(**{**values, **changes}) is False
