"""ZDS Invertech adapter. HA owns local execution; GrowMaster owns demand.

No writes to motor start/stop (1001) or input polarity (4043). Register indexes
are one-based; HA wire addresses are index - 1. See docs/invertech.md.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Switch = Annotated[str, Field(pattern=r"^switch\.[a-z0-9_]+$", max_length=150)]
BinarySensor = Annotated[str, Field(pattern=r"^binary_sensor\.[a-z0-9_]+$", max_length=150)]


class Station(Input):
    running_entity: BinarySensor
    pressure_bar: float = Field(gt=0, le=999.9, multiple_of=0.1)
    max_run_seconds: int = Field(ge=1, le=86400, strict=True)


class Config(Input):
    enabled: bool = False
    commissioned: bool = False
    # The current HA package requires HA and its independent safety chain on site.
    # A home HA across Tailscale cannot be the local real-time pump executor.
    executor_topology: Literal["unverified", "garden_local_ha"] = "unverified"
    gateway_host: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.:-]{0,252}$")
    gateway_port: int = Field(default=502, ge=1, le=65535)
    transport: Literal["tcp", "rtuovertcp"] = "rtuovertcp"
    slave: int = Field(default=1, ge=1, le=247)
    pump_enable_entity: Switch
    # Independent, fail-open watchdog / wired safety chain, not a software helper.
    safety_ready_entity: BinarySensor
    controller_entities: list[Switch] = Field(min_length=1, max_length=2)
    max_pressure_bar: float = Field(gt=0, le=999.9, multiple_of=0.1)
    stations: dict[Switch, Station] = Field(min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def disarm_legacy_config(cls, value):
        """Settings saved before the topology gate load as disabled, never armed.

        They must still load: closing an open manual session needs the entity
        list to confirm that the pump and valves are idle.
        """
        if isinstance(value, dict) and value.get("enabled") and "executor_topology" not in value:
            return {**value, "enabled": False}
        return value

    @model_validator(mode="after")
    def safe_config(self):
        if self.enabled and self.executor_topology != "garden_local_ha":
            raise ValueError("Ta izvajalnik zahteva Home Assistant lokalno na vrtu z neodvisno varnostno verigo; domači HA prek 4G ni dovoljen.")
        if self.enabled and not self.commissioned:
            raise ValueError("Najprej potrdi lokalni varnostni preizkus in vezavo dovoljenja črpalke.")
        if any(s.pressure_bar > self.max_pressure_bar for s in self.stations.values()):
            raise ValueError("Tlak cone presega varnostno omejitev.")
        if len({s.running_entity for s in self.stations.values()}) != len(self.stations):
            raise ValueError("Vsak ventil potrebuje svoj senzor delovanja.")
        if len(set(self.controller_entities)) != len(self.controller_entities):
            raise ValueError("Krmilniki morajo biti različni.")
        if self.pump_enable_entity in {*self.stations, *self.controller_entities}:
            raise ValueError("Dovoljenje črpalke ne sme biti ventil ali krmilnik.")
        return self


# Raw telemetry: conversion happens exactly once, in decode(). Power raw x 100 W.
REGISTERS = {
    1052: ("setpoint_requested_bar", "holding", 0.1),
    5152: ("pressure_bar", "input", 0.1),
    5153: ("setpoint_bar", "input", 0.1),
    5155: ("current_a", "input", 0.1),
    5156: ("frequency_hz", "input", 0.1),
    5157: ("power_w", "input", 100),
    5161: ("status", "input", 1),
    5162: ("alarm_low", "input", 1),
    5213: ("alarm_high", "input", 1),
}


# Operating states, register 5161 (NASTEC Modbus manual V5.0, section 12.3).
# Pressure may be written only while the inverter is ON and the motor is stopped.
# State 5 is "inverter OFF, ramp down after a stop command", so it is not writable.
WRITABLE_STATES = (2, 4)  # Standby; stopped by digital input.
RUNNING_STATES = (2, 4, 6, 8)  # Also running and ramp-down to standby.
INHIBIT_RAMP_DOWN_STATE = 10  # Expected only after pump permission was removed.


def fingerprint(config):
    settings = config.model_dump(exclude={"enabled", "commissioned"})
    settings["executor_version"] = 3  # Corrected operating states require a matching local package.
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def decode(raw):
    values = {}
    for register, (name, _, scale) in REGISTERS.items():
        value = raw[register]
        maximum = 9999 if register in (1052, 5152, 5153, 5156) else 2680 if register == 5155 else 10 if register == 5161 else 65535
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"Neveljavna vrednost registra {register}.")
        values[name] = round(value * scale, 1)
    values["alarm_bits"] = raw[5162] | (raw[5213] << 16)
    return values


def fresh(entity, now, max_age=20):
    # last_changed is not a sample timestamp; unchanged good measurements age too.
    stamp = datetime.fromisoformat(entity["last_reported"])
    return stamp.utcoffset() is not None and 0 <= (now - stamp).total_seconds() <= max_age


def telemetry(states, now=None):
    now = now or datetime.now(timezone.utc)
    by_id = {entity["entity_id"]: entity for entity in states}
    raw = {}
    for register in REGISTERS:
        entity = by_id[f"sensor.growmaster_invertech_{register}"]
        if not fresh(entity, now):
            raise ValueError(f"Zastarel register {register}.")
        value = Decimal(entity["state"])
        if not value.is_finite() or value != value.to_integral_value():
            raise ValueError("Modbus vrednost ni celo število.")
        raw[register] = int(value)
    result = decode(raw)
    eeprom = by_id["binary_sensor.growmaster_invertech_eeprom"]
    if not fresh(eeprom, now) or eeprom["state"] not in ("on", "off"):
        raise ValueError("P024 ni sveže potrjen.")
    result["eeprom_off"] = eeprom["state"] == "off"
    result["ram_write_allowed"] = result["eeprom_off"] and raw[5161] in WRITABLE_STATES and result["alarm_bits"] == 0
    return result


def fetch_states(client, base_url, headers):
    response = client.get(f"{base_url}/api/states", headers=headers)
    response.raise_for_status()
    states = response.json()
    if not isinstance(states, list):
        raise ValueError("Neveljaven odgovor Home Assistanta.")
    return states


def submit_one(config, readiness, day_runs, persist, client, base_url, headers, now, *, pressure_bar=None):
    """One bounded local job per pass. Persist intent before sending; never retry it."""
    if not config.enabled or config.executor_topology != "garden_local_ha":
        return {"status": "blocked", "reason": "Invertech nima potrjenega lokalnega HA izvajalnika na vrtu.", "started": 0}
    states = fetch_states(client, base_url, headers)
    # Samples can arrive during the HTTP request; validate against receipt time.
    measured = telemetry(states, datetime.now(timezone.utc))
    by_id = {e["entity_id"]: e for e in states}
    required = {"script.growmaster_invertech_run": "off", "script.growmaster_invertech_stop": "off",
                "script.growmaster_invertech_abort": "off", "input_boolean.growmaster_invertech_fault": "off",
                config.pump_enable_entity: "off", config.safety_ready_entity: "on"}
    required["sensor.growmaster_invertech_configuration"] = fingerprint(config)
    required.update({s.running_entity: "off" for s in config.stations.values()})
    if not measured["ram_write_allowed"] or measured["frequency_hz"] != 0 or measured["pressure_bar"] > config.max_pressure_bar:
        return {"status": "blocked", "reason": "Inverter ni pripravljen za varen RAM zapis.", "started": 0}
    if any(by_id.get(e, {}).get("state") != expected for e, expected in required.items()):
        return {"status": "blocked", "reason": "Lokalni izvajalnik ni pripravljen ali je zaseden.", "started": 0}
    actions = [r.get("action") for r in readiness["rows"] if r.get("ready") and r.get("decision") == "irrigate"]
    actions += [g.get("action") for g in readiness.get("valve_groups", []) if g.get("status") == "draft"]
    for action in actions:
        if not action or action.get("action") not in ("opensprinkler.run", "opensprinkler.run_station"):
            continue
        data = action.get("data", {})
        station = data.get("entity_id") or action.get("target", {}).get("entity_id")
        if station in day_runs:
            continue
        settings = config.stations.get(station)
        seconds = data.get("run_seconds")
        if settings is None or type(seconds) is not int or not 30 <= seconds <= settings.max_run_seconds:
            return {"status": "blocked", "reason": "Ventil ali trajanje ni v lokalnih omejitvah.", "started": 0}
        pressure = settings.pressure_bar if pressure_bar is None else pressure_bar
        raw_pressure = Decimal(str(pressure)) * 10
        if not raw_pressure.is_finite() or raw_pressure != raw_pressure.to_integral_value() or not 0 < pressure <= min(settings.pressure_bar, config.max_pressure_bar):
            return {"status": "blocked", "reason": "Tlak presega dovoljeno omejitev ventila ali ni na desetinko bara.", "started": 0}
        day_runs[station] = {"station": station, "status": "pending", "started_at": now.isoformat(),
                             "run_seconds": seconds, "pressure_bar": pressure}
        persist()
        try:
            response = client.post(f"{base_url}/api/services/script/turn_on", headers=headers,
                json={"entity_id": "script.growmaster_invertech_run", "variables": {
                    "station": station, "run_seconds": seconds,
                    "pressure_raw": int(raw_pressure),
                    "expires_at": now.timestamp() + 15}})
            response.raise_for_status()
            day_runs[station]["status"] = "submitted"
        except httpx.HTTPError:
            day_runs[station]["status"] = "uncertain"
        persist()
        return {"status": day_runs[station]["status"], "started": int(day_runs[station]["status"] == "submitted"),
                "note": "Oddano lokalnemu izvajalniku; to ni potrditev dejansko zalite vode."}
    return {"status": "no_irrigation", "started": 0}
