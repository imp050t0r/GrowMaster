import test from "node:test";
import assert from "node:assert/strict";
import {invertechForm, invertechPayload, waveshareCForm, applyGatewayToInvertech, invertechState} from "./invertechSettings.js";

const config = {enabled: true, commissioned: true, executor_topology: "garden_local_ha", gateway_host: "192.168.10.20", gateway_port: 502,
  transport: "rtuovertcp", slave: 1, pump_enable_entity: "switch.pump", safety_ready_entity: "binary_sensor.safety",
  controller_entities: ["switch.controller"], max_pressure_bar: 3,
  stations: {"switch.bed_1": {running_entity: "binary_sensor.bed_1", pressure_bar: 2.5, max_run_seconds: 3600}}};

test("saving settings always disables execution, even for an enabled configuration", () => {
  assert.deepEqual(invertechPayload(invertechForm(config)), {...config, enabled: false});
});
test("new configuration does not assume pressure, commissioned hardware or a station", () => {
  const form = invertechForm(null);
  assert.equal(form.commissioned, false);
  assert.equal(form.max_pressure_bar, "");
  assert.deepEqual(form.stations, []);
  assert.throws(() => invertechPayload(form));
});
test("duplicate station IDs cannot silently overwrite one another", () => {
  const form = invertechForm(config);
  form.stations.push({...form.stations[0], running_entity: "binary_sensor.other"});
  assert.throws(() => invertechPayload(form), /enolična/);
});
test("two valves cannot share a running-state sensor", () => {
  const form = invertechForm(config);
  form.stations.push({...form.stations[0], entity: "switch.other"});
  assert.throws(() => invertechPayload(form), /enolična/);
});
for (const value of ["", "NaN", "Infinity", "3.1", "2.55", "-1"]) {
  test(`invalid or excessive pressure rejected: ${JSON.stringify(value)}`, () => {
    const form = invertechForm(config);
    form.stations[0].pressure_bar = value;
    assert.throws(() => invertechPayload(form));
  });
}
for (const value of ["", "29", "120.5", "86401"]) {
  test(`runtime outside local executor limits rejected: ${JSON.stringify(value)}`, () => {
    const form = invertechForm(config);
    form.stations[0].max_run_seconds = value;
    assert.throws(() => invertechPayload(form));
  });
}
test("100 valves survive conversion; a 101st is rejected", () => {
  const form = invertechForm(config);
  form.stations = Array.from({length: 100}, (_, i) => ({...form.stations[0], entity: `switch.bed_${i}`, running_entity: `binary_sensor.bed_${i}`}));
  assert.equal(Object.keys(invertechPayload(form).stations).length, 100);
  form.stations.push({...form.stations[0], entity: "switch.bed_extra"});
  assert.throws(() => invertechPayload(form), /100/);
});
test("pump permission cannot be the controller or station switch", () => {
  for (const id of ["switch.controller", "switch.bed_1"]) {
    const form = invertechForm(config);
    form.pump_enable_entity = id;
    assert.throws(() => invertechPayload(form), /ločeno/);
  }
});
test("entity domains and Modbus address are validated", () => {
  for (const patch of [{safety_ready_entity: "switch.safety"}, {slave: "248"}, {slave: "1.5"}, {gateway_port: "0"}]) {
    assert.throws(() => invertechPayload({...invertechForm(config), ...patch}));
  }
});

test("new gateway defaults to real Modbus TCP but cannot commission itself", () => {
  const form = invertechForm(null);
  assert.equal(form.transport, "tcp");
  assert.equal(form.commissioned, false);
});
test("Waveshare C preset retains host and stations but requires fresh commissioning", () => {
  const form = invertechForm(config);
  const preset = waveshareCForm({...form, gateway_host: "192.168.8.254", gateway_port: "4196"});
  assert.equal(preset.gateway_host, "192.168.8.254");
  assert.equal(preset.gateway_port, "502");
  assert.equal(preset.transport, "tcp");
  assert.equal(preset.commissioned, false);
  assert.deepEqual(preset.stations, form.stations);
  assert.equal(invertechPayload(preset).enabled, false);
});

test("saved gateway pre-fills full Invertech form without changing safety mappings", () => {
  const full = invertechForm(config);
  const updated = applyGatewayToInvertech(full, {
    gateway_host: "192.168.8.254", gateway_port: 502, transport: "tcp", slave: 1
  });
  assert.equal(updated.gateway_host, "192.168.8.254");
  assert.equal(updated.gateway_port, "502");
  assert.equal(updated.transport, "tcp");
  assert.equal(updated.slave, "1");
  assert.equal(updated.commissioned, false);
  assert.deepEqual(updated.stations, full.stations);
  assert.equal(invertechPayload(updated).enabled, false);
});

test("home HA topology remains unverified and is never silently confirmed", () => {
  const full = invertechForm(null);
  assert.equal(full.executor_topology, "unverified");
  assert.equal(full.commissioned, false);
  const preset = waveshareCForm({...invertechForm(config), executor_topology: "unverified"});
  assert.equal(preset.executor_topology, "unverified");
  assert.equal(preset.commissioned, false);
  const payload = invertechPayload(preset);
  assert.equal(payload.enabled, false);
  assert.equal(payload.executor_topology, "unverified");
});

test("state codes are described according to the Modbus manual", () => {
  assert.equal(invertechState(6), "6 – motor teče");
  assert.equal(invertechState(5), "5 – izključen, motor se ustavlja");
  assert.equal(invertechState(11), "11 – neznano stanje");
});
