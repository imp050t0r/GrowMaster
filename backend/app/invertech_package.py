"""Generate a site-specific HA package (JSON is valid YAML), disabled on startup."""
from app.invertech import INHIBIT_RAMP_DOWN_STATE, REGISTERS, RUNNING_STATES, WRITABLE_STATES, fingerprint


def ha_package(config):
    def call(action, entity=None, data=None, **extra):
        value = {"action": action, **extra}
        if entity is not None:
            value["target"] = {"entity_id": entity}
        if data is not None:
            value["data"] = data
        return value

    def condition(value):
        return {"condition": "template", "value_template": value}

    def wait(value, seconds=15):
        return {"wait_template": value, "timeout": {"seconds": seconds}, "continue_on_timeout": False}

    names = [f"sensor.growmaster_invertech_{r}" for r in REGISTERS]
    names += ["binary_sensor.growmaster_invertech_eeprom", config.safety_ready_entity]
    names += [s.running_entity for s in config.stations.values()]
    # Evaluate inside each local watchdog pass, not through a cached template sensor.
    state = "states('sensor.growmaster_invertech_5161')"
    ready_state = f"{state} in {[str(s) for s in WRITABLE_STATES]}"
    # Ramp-down by digital input is normal only once permission has been removed.
    # With permission still on it means the wired chain tripped: abort and latch.
    running_state = (f"({state} in {[str(s) for s in RUNNING_STATES]} or ({state} == '{INHIBIT_RAMP_DOWN_STATE}' "
                     f"and is_state('{config.pump_enable_entity}','off')))")
    def health_with(state_condition):
        return """{% set ns = namespace(ok=true) %}
{% for id in """ + repr(names) + """ %}
{% set e = states[id] %}
{% if e is undefined or e is none or e.state in ['unknown','unavailable'] or
  not (0 <= as_timestamp(now()) - as_timestamp(e.last_reported, 0) <= 20) %}
{% set ns.ok = false %}{% endif %}{% endfor %}
{{ ns.ok and is_state('binary_sensor.growmaster_invertech_eeprom','off')
and is_state('""" + config.safety_ready_entity + """','on')
and is_state('input_boolean.growmaster_invertech_fault','off')
and 0 <= as_timestamp(now()) - as_timestamp(states('input_datetime.growmaster_invertech_heartbeat'),0) <= 30
and """ + state_condition + """
and states('sensor.growmaster_invertech_5162') == '0'
and states('sensor.growmaster_invertech_5213') == '0'
and 0 <= states('sensor.growmaster_invertech_5152')|float(-1) <= """ + str(round(config.max_pressure_bar * 10)) + """
and 0 <= states('sensor.growmaster_invertech_5155')|float(-1) <= 2680
and 0 <= states('sensor.growmaster_invertech_5156')|float(-1) <= 9999 }}"""
    health, ready = health_with(running_state), health_with(ready_state)
    running = [s.running_entity for s in config.stations.values()]
    any_running = "{{ expand(" + repr(running) + ") | selectattr('state','eq','on') | list | count > 0 }}"
    idle = "{{ expand(" + repr(running) + ") | selectattr('state','eq','off') | list | count == " + str(len(running)) + " }}"
    stopped = "{{ is_state('" + config.pump_enable_entity + "','off') and states('sensor.growmaster_invertech_5156') == '0' and 0 <= as_timestamp(now()) - as_timestamp(states.sensor.growmaster_invertech_5156.last_reported,0) <= 10 }}"
    sensors = [{"name": f"GrowMaster Invertech {r}", "unique_id": f"growmaster_invertech_{r}",
                "slave": config.slave, "address": r - 1, "input_type": kind,
                "data_type": "uint16", "scan_interval": 2}
               for r, (_, kind, _) in REGISTERS.items()]
    limits = {station: {"running": s.running_entity, "seconds": s.max_run_seconds,
                         "pressure": round(s.pressure_bar * 10)} for station, s in config.stations.items()}
    stop_sequence = [
        {"variables": {"stop_requested_at": "{{ as_timestamp(now()) }}"}},
        call("switch.turn_off", config.pump_enable_entity),
        wait(stopped[:-3] + " and as_timestamp(states.sensor.growmaster_invertech_5156.last_reported,0) > stop_requested_at|float }}"),
        # Do not close the final water path until the motor is confirmed stopped.
        call("opensprinkler.stop", config.controller_entities, {}),
    ]
    abort_sequence = [
        call("input_boolean.turn_on", "input_boolean.growmaster_invertech_fault"),
        call("script.turn_off", "script.growmaster_invertech_run"),
        call("script.growmaster_invertech_stop"),
    ]
    sequence = [
        {"variables": {"limits": limits}},
        condition("{{ station in limits and run_seconds is integer and 30 <= run_seconds <= limits[station].seconds and pressure_raw is integer and 0 < pressure_raw <= limits[station].pressure and 0 < expires_at|float(0) - as_timestamp(now()) <= 15 }}"),
        condition(ready), condition(idle), condition(stopped),
        condition("{{ is_state('script.growmaster_invertech_stop','off') and is_state('script.growmaster_invertech_abort','off') }}"),
        {"variables": {"requested_at": "{{ as_timestamp(now()) }}"}},
        {"if": [condition("{{ states('sensor.growmaster_invertech_5153')|int(-1) != pressure_raw }}")],
         "then": [call("modbus.write_register", data={"hub": "growmaster_invertech", "slave": config.slave,
                                                        "address": 1051, "value": "{{ pressure_raw }}"}),
                  wait("{{ states('sensor.growmaster_invertech_5153')|int(-1) == pressure_raw and as_timestamp(states.sensor.growmaster_invertech_5153.last_reported,0) > requested_at|float }}")]},
        condition(ready),
        # The controller itself bounds valve runtime if HA or its LAN disappears.
        {"variables": {"opened_at": "{{ as_timestamp(now()) }}"}},
        call("opensprinkler.run_station", "{{ station }}", {"run_seconds": "{{ run_seconds }}", "queue_option": "preempt"}),
        wait("{{ is_state(limits[station].running,'on') and as_timestamp(states[limits[station].running].last_reported,0) >= opened_at|float }}", 10),
        condition(ready),
        condition("{{ opened_at|float + run_seconds - as_timestamp(now()) > 15 }}"),
        call("switch.turn_on", config.pump_enable_entity),
        wait("{{ is_state('" + config.pump_enable_entity + "','on') }}", 5),
        {"delay": {"seconds": "{{ [0, opened_at|float + run_seconds - as_timestamp(now()) - 15] | max }}"}},
        call("script.growmaster_invertech_stop"),
    ]
    # A failed script (including an HA action exception) is caught independently.
    active = "{{ is_state('script.growmaster_invertech_run','on') or not is_state('" + config.pump_enable_entity + "','off') or (" + any_running[3:-3] + ") }}"
    return {
        "template": [{"sensor": [{"name": "GrowMaster Invertech Configuration", "unique_id": "growmaster_invertech_configuration", "state": fingerprint(config)}]}],
        "modbus": [{"name": "growmaster_invertech", "type": config.transport,
                    "host": config.gateway_host, "port": config.gateway_port, "timeout": 2,
                    "sensors": sensors, "binary_sensors": [{"name": "GrowMaster Invertech EEPROM",
                        "unique_id": "growmaster_invertech_eeprom", "slave": config.slave,
                        "address": 4033, "input_type": "coil", "scan_interval": 2}]}],
        "input_boolean": {"growmaster_invertech_fault": {"name": "GrowMaster local fault / commissioning lock", "initial": True}},
        "input_datetime": {"growmaster_invertech_heartbeat": {"has_date": True, "has_time": True,
                                                                "initial": "2000-01-01 00:00:00"}},
        "script": {
            "growmaster_invertech_run": {"alias": "GrowMaster bounded local watering", "mode": "single", "max_exceeded": "warning", "sequence": sequence},
            "growmaster_invertech_stop": {"alias": "GrowMaster stop pump then valves", "mode": "single", "sequence": stop_sequence},
            "growmaster_invertech_abort": {"alias": "GrowMaster latched local abort", "mode": "single", "sequence": abort_sequence},
        },
        "automation": [
            {"id": "growmaster_invertech_watchdog", "alias": "GrowMaster local watchdog",
             "mode": "single", "triggers": [{"trigger": "time_pattern", "seconds": "/2"}],
             "conditions": [condition(active)],
             "actions": [{"if": [condition(health), condition("{{ is_state('script.growmaster_invertech_run','on') or is_state('script.growmaster_invertech_stop','on') }}"),
                                  condition("{{ is_state('" + config.pump_enable_entity + "','off') or (" + any_running[3:-3] + ") }}")],
                          "then": [], "else": [call("script.growmaster_invertech_abort")]}]},
            {"id": "growmaster_invertech_restart", "alias": "GrowMaster restart safety",
             "mode": "single", "triggers": [{"trigger": "homeassistant", "event": "start"}, {"trigger": "homeassistant", "event": "shutdown"}],
             "actions": [call("script.growmaster_invertech_abort")]},
        ],
    }
