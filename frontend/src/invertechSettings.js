export function invertechForm(config) {
  return {
    gateway_host: config?.gateway_host || "", gateway_port: String(config?.gateway_port ?? 502),
    transport: config?.transport || "tcp", slave: String(config?.slave ?? 1),
    pump_enable_entity: config?.pump_enable_entity || "", safety_ready_entity: config?.safety_ready_entity || "",
    controller1: config?.controller_entities?.[0] || "", controller2: config?.controller_entities?.[1] || "",
    max_pressure_bar: String(config?.max_pressure_bar ?? ""), commissioned: config?.commissioned === true,
    executor_topology: config?.executor_topology || "unverified",
    stations: Object.entries(config?.stations || {}).map(([entity, s]) => ({entity,
      running_entity: s.running_entity, pressure_bar: String(s.pressure_bar), max_run_seconds: String(s.max_run_seconds)})),
  };
}

export function invertechPayload(form) {
  const number = (value, min, max, integer = false) => {
    const n = Number(value);
    if (String(value).trim() === "" || !Number.isFinite(n) || n < min || n > max ||
        (integer ? !Number.isInteger(n) : Math.abs(n * 10 - Math.round(n * 10)) > 1e-8)) {
      throw new Error("Preveri številčne vrednosti: tlak na desetinko bara, čas in naslovi kot cela števila.");
    }
    return n;
  };
  const entity = (value, domain) => {
    const id = value.trim();
    if (id.length > 150 || !new RegExp(`^${domain}\\.[a-z0-9_]+$`).test(id)) throw new Error(`Vnesi veljavno oznako ${domain}.… iz Home Assistanta.`);
    return id;
  };
  if (!["unverified", "garden_local_ha"].includes(form.executor_topology || "unverified")) {
    throw new Error("Neveljavna lokacija izvajalnika črpalke.");
  }
  if (!form.gateway_host.trim()) throw new Error("Vnesi naslov pretvornika RS485–Ethernet.");
  if (!form.stations.length || form.stations.length > 100) throw new Error("Dodaj od 1 do 100 ventilov.");
  const maximum = number(form.max_pressure_bar, 0.1, 999.9);
  const stations = {}, running = new Set();
  for (const row of form.stations) {
    const id = entity(row.entity, "switch"), sensor = entity(row.running_entity, "binary_sensor");
    if (Object.hasOwn(stations, id) || running.has(sensor)) throw new Error("Ventil in njegov senzor delovanja morata biti enolična.");
    running.add(sensor);
    stations[id] = {running_entity: sensor, pressure_bar: number(row.pressure_bar, 0.1, maximum),
      max_run_seconds: number(row.max_run_seconds, 30, 86400, true)};
  }
  const controllers = [entity(form.controller1, "switch")];
  if (form.controller2.trim()) controllers.push(entity(form.controller2, "switch"));
  if (new Set(controllers).size !== controllers.length) throw new Error("Krmilnika morata biti različna.");
  const permission = entity(form.pump_enable_entity, "switch");
  if (Object.hasOwn(stations, permission) || controllers.includes(permission)) throw new Error("Dovoljenje črpalke mora biti ločeno od ventilov in krmilnikov.");
  return {enabled: false, commissioned: form.commissioned === true,
    executor_topology: form.executor_topology || "unverified",
    gateway_host: form.gateway_host.trim(), gateway_port: number(form.gateway_port, 1, 65535, true),
    transport: form.transport, slave: number(form.slave, 1, 247, true),
    pump_enable_entity: permission, safety_ready_entity: entity(form.safety_ready_entity, "binary_sensor"),
    controller_entities: controllers, max_pressure_bar: maximum, stations};
}

/** Select Modbus TCP-to-RTU for Waveshare RS485 TO ETH (C); never arm the pump. */
export function waveshareCForm(form) {
  return {...form, gateway_port: "502", transport: "tcp", commissioned: false};
}

/** Copy network-only settings into the commissioning form without arming hardware. */
export function applyGatewayToInvertech(form, gateway) {
  if (!gateway) return {...form, commissioned: false};
  return {
    ...form,
    gateway_host: gateway.gateway_host,
    gateway_port: String(gateway.gateway_port),
    transport: gateway.transport,
    slave: String(gateway.slave),
    commissioned: false,
  };
}

// Register 5161, NASTEC Modbus manual V5.0, section 12.3.
const INVERTECH_STATES = ["izključen, motor stoji", "izključen, alarm", "pripravljen, motor stoji", "motor stoji, ni vode",
  "motor stoji, digitalni vhod", "izključen, motor se ustavlja", "motor teče", "alarm, motor se ustavlja",
  "motor se ustavlja v pripravljenost", "motor se ustavlja, ni vode", "motor se ustavlja, digitalni vhod"];
export function invertechState(code) {
  return `${code} – ${INVERTECH_STATES[code] ?? "neznano stanje"}`;
}
