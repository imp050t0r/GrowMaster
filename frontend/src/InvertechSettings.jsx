import React, {useEffect, useState} from "react";
import {apiRequest} from "./platform";
import {invertechForm, invertechPayload, waveshareCForm, applyGatewayToInvertech, invertechState} from "./invertechSettings.js";

export function InvertechSettings({haConfigured}) {
  const [saved, setSaved] = useState(null), [form, setForm] = useState(() => invertechForm(null));
  const [loading, setLoading] = useState(true), [loaded, setLoaded] = useState(false), [busy, setBusy] = useState(false);
  const [error, setError] = useState(""), [message, setMessage] = useState(""), [snapshot, setSnapshot] = useState(null);
  const [gateway, setGateway] = useState({gateway_host: "192.168.8.254", gateway_port: "502", transport: "tcp", slave: "1"});
  const [gatewaySaved, setGatewaySaved] = useState(false);
  const [safetySimulation, setSafetySimulation] = useState(null);
  const [leaseDemo, setLeaseDemo] = useState(null);
  const dirty = JSON.stringify(form) !== JSON.stringify(invertechForm(saved));
  async function load() {
    setLoading(true); setError("");
    try {const value = await apiRequest("/api/irrigation/invertech/config"); setSaved(value); setForm(invertechForm(value)); setLoaded(true);}
    catch(e) {setError(e.message);} finally {setLoading(false);}
  }
  useEffect(() => {
    let closed = false;
    apiRequest("/api/irrigation/invertech/config").then(value => {
      if (!closed) {setSaved(value); setForm(invertechForm(value)); setLoaded(true);}
    }).catch(e => {if (!closed) setError(e.message);}).finally(() => {if (!closed) setLoading(false);});
    apiRequest("/api/irrigation/invertech/gateway").then(value => {
      if (!closed && value) {setGateway({gateway_host: value.gateway_host, gateway_port: String(value.gateway_port), transport: value.transport, slave: String(value.slave)}); setGatewaySaved(true);}
    }).catch(e => {if (!closed) setError(e.message);});
    return () => {closed = true;};
  }, []);
  function saveGateway(event) {
    event.preventDefault();
    action(async () => {
      const host = gateway.gateway_host.trim(), port = Number(gateway.gateway_port), slave = Number(gateway.slave);
      if (!/^[a-zA-Z0-9][a-zA-Z0-9.:-]{0,252}$/.test(host) ||
        !Number.isInteger(port) || port < 1 || port > 65535 ||
        !Number.isInteger(slave) || slave < 1 || slave > 247 ||
        !["tcp", "rtuovertcp"].includes(gateway.transport)) throw new Error("Preveri naslov, vrata, protokol in Modbus ID.");
      await apiRequest("/api/irrigation/invertech/gateway", {method: "PUT",
        body: JSON.stringify({gateway_host: host, gateway_port: port, transport: gateway.transport, slave})});
      setGatewaySaved(true);
      setMessage("Omrežne nastavitve so shranjene. To NI test Modbus povezave in ne omogoči črpalke.");
    });
  }
  function change(key, value) {
    setForm(current => ({...current, [key]: value, commissioned: key === "commissioned" ? value : false}));
    setMessage(""); setSnapshot(null);
  }
  async function action(run) {
    setBusy(true); setError(""); setMessage("");
    try {await run();} catch(e) {setError(e.message);} finally {setBusy(false);}
  }
  function save(event) {
    event.preventDefault();
    action(async () => {
      const value = await apiRequest("/api/irrigation/invertech/config", {method: "PUT", body: JSON.stringify(invertechPayload(form))});
      setSaved(value); setForm(invertechForm(value));
      setMessage("Nastavitve so shranjene, integracija je izključena. Po spremembi povezav ali omejitev prenesi in namesti nov paket HA.");
    });
  }
  function toggle() {
    action(async () => {
      const value = await apiRequest("/api/irrigation/invertech/config", {method: "PUT", body: JSON.stringify({...saved, enabled: !saved.enabled})});
      setSaved(value);
      setMessage(value.enabled ? "Integracija je vključena. Izvedba zahteva tudi vključeno samodejno zalivanje in sproščen lokalni varnostni nadzor HA." : "Integracija je izključena. Lokalno dovoljenje poteče najpozneje v 32 sekundah, nato sledi ustavljanje motorja.");
    });
  }
  function download() {
    action(async () => {
      const value = await apiRequest("/api/irrigation/invertech/ha-package");
      const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: "application/yaml"}));
      const link = document.createElement("a"); link.href = url; link.download = "growmaster_invertech.yaml";
      document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setMessage("Paket je pripravljen za prenos. Namesti ga v lokalni Home Assistant; prenos ga ne namesti.");
    });
  }
  function simulateLocalLease() {
    setLeaseDemo(null);
    action(async () => {
      const result = await apiRequest("/api/irrigation/invertech/local-lease-simulation");
      setLeaseDemo(result);
      setMessage("Prikazan je samo programski model lokalnega dovoljenja; naprave niso vključene.");
    });
  }
  function simulateSafety() {
    setSafetySimulation(null);
    action(async () => {
      const result = await apiRequest("/api/irrigation/invertech/safety-simulation");
      setSafetySimulation(result);
      setMessage("Simulacija je izvedena brez komunikacije z napravami. To NI fizični varnostni preizkus.");
    });
  }
  function readStatus() {
    setSnapshot(null);
    action(async () => {const result = await apiRequest("/api/irrigation/invertech/status"); setSnapshot({values: result.telemetry, at: new Date().toLocaleString()});});
  }
  const field = (key, label, options = {}) => <label>{label}<input required maxLength={150} {...options} value={form[key]} onChange={e => change(key, e.target.value)}/></label>;
  return <section className="irrigation-automation" aria-label="ZDS Invertech 1150">
    <h3>ZDS Invertech 1150</h3>
    <p>GrowMaster določa namakanje. Izvedba črpalke in varnostni nadzor morata delovati lokalno na vrtu tudi ob izpadu 4G/Tailscale; Home Assistant samo na domači lokaciji za to ne zadostuje.</p>
    <p>Če Invertech še ni nameščen, pripravi samo omrežno povezavo. Ne potrjuj lokalnega varnostnega preizkusa in ne vklapljaj izvajanja.</p>
    <p>Shranjeno stanje: <strong>{loading ? "Nalagam …" : !loaded ? "Ni prebrano" : saved?.enabled ? "VKLJUČENO" : "IZKLJUČENO"}</strong></p>
    {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    {!loaded && !loading && <button type="button" className="secondary-button" onClick={load}>PONOVI BRANJE NASTAVITEV</button>}
    {saved?.enabled && <button type="button" className="secondary-button" disabled={busy || loading} onClick={toggle}>IZKLJUČI INVERTECH</button>}
    <form onSubmit={saveGateway} className="planning-form" aria-label="Priprava omrežja Waveshare">
      <fieldset disabled={busy || saved?.enabled}>
        <legend>Waveshare (C) – priprava povezave, brez frekvenčnika</legend>
        <p>Potrjen je bil samo dostop TCP do 192.168.8.254:502. Frekvenčnik še ni nameščen. Te nastavitve se shranijo ločeno in ne aktivirajo avtomatike.</p>
        <label>IP pretvornika<input required value={gateway.gateway_host} onChange={e => {setGateway({...gateway, gateway_host: e.target.value});setGatewaySaved(false);}}/></label>
        <label>TCP vrata<input required type="number" min="1" max="65535" value={gateway.gateway_port} onChange={e => {setGateway({...gateway, gateway_port: e.target.value});setGatewaySaved(false);}}/></label>
        <label>Prenos<select value={gateway.transport} onChange={e => {setGateway({...gateway, transport: e.target.value});setGatewaySaved(false);}}>
          <option value="tcp">Modbus TCP → RTU (Waveshare C)</option><option value="rtuovertcp">RTU over TCP</option>
        </select></label>
        <label>Modbus naslov inverterja (za pozneje)<input required type="number" min="1" max="247" value={gateway.slave} onChange={e => {setGateway({...gateway, slave: e.target.value});setGatewaySaved(false);}}/></label>
        <button type="submit" className="secondary-button">SHRANI SAMO OMREŽNE NASTAVITVE</button>
        <p role="status">{gatewaySaved ? "Omrežne nastavitve so shranjene; povezava RS485 ni preizkušena." : "Omrežne nastavitve niso potrjeno shranjene."}</p>
      </fieldset>
    </form>
    <details>
      <summary>Povezava, varnost in ventili</summary>
      <form onSubmit={save}>
        <fieldset disabled={busy || loading || !loaded} className="planning-form">
          <legend>Povezava na lokaciji namakanja</legend>
          <p>Waveshare RS485 TO ETH (C) je prehod Modbus TCP → RTU. Za njegovo uporabo izberi TCP in vrata 502. Uspešen omrežni test še ne pomeni delujočega RS485 ali nameščenega frekvenčnika.</p>
          <button type="button" className="secondary-button" onClick={() => {setForm(current => waveshareCForm(current)); setMessage("Izbran Waveshare (C): Modbus TCP, vrata 502. Vnesi njegov IP. Integracija ostane brez potrditve zagona."); setSnapshot(null);}} disabled={busy || loading || !loaded}>NASTAVI WAVESHARE (C)</button>
          <button type="button" className="secondary-button" disabled={busy || loading || !loaded || !gatewaySaved}
            onClick={() => {setForm(current => applyGatewayToInvertech(current, gateway)); setSnapshot(null);
              setMessage("Naslov in Modbus nastavitve so prenesene v obrazec Invertech. Varnostnega preizkusa to ne potrdi; črpalka ostane izključena.");}}>
            PRENESI SHRANJENE NASTAVITVE WAVESHARE
          </button>
          {field("gateway_host", "Naslov pretvornika RS485–Ethernet", {maxLength: 253, placeholder: "192.168.8.254"})}
          {field("gateway_port", "Vrata", {type: "number", min: 1, max: 65535, step: 1})}
          <label>Vrsta pretvornika<select value={form.transport} onChange={e => change("transport", e.target.value)}><option value="rtuovertcp">Prosojni RS485–Ethernet (RTU over TCP)</option><option value="tcp">Prehod Modbus TCP → RTU</option></select></label>
          {field("slave", "Naslov Modbus inverterja", {type: "number", min: 1, max: 247, step: 1})}
          {field("max_pressure_bar", "Največji dovoljeni tlak (bar)", {type: "number", min: 0.1, max: 999.9, step: 0.1})}
          <label>Lokacija varnostnega izvajalnika
            <select value={form.executor_topology} onChange={e => change("executor_topology", e.target.value)}>
              <option value="unverified">HA doma / lokalni izvajalnik še ni preverjen – blokirano</option>
              <option value="garden_local_ha">Home Assistant dejansko na vrtu z neodvisno fizično varnostno verigo</option>
            </select>
          </label>
          {form.executor_topology !== "garden_local_ha" && <p role="status">Zagon Invertech je blokiran. Trenutna arhitektura s HA doma zahteva ločeno lokalno varnostno rešitev na vrtu.</p>}
          {field("pump_enable_entity", "Lokalno dovoljenje črpalke v HA", {placeholder: "switch.pump_permission"})}
          {field("safety_ready_entity", "Senzor fizične varnostne verige v HA", {placeholder: "binary_sensor.wired_safety"})}
          {field("controller1", "Prvi krmilnik OpenSprinkler v HA", {placeholder: "switch.controller_enabled"})}
          {field("controller2", "Drugi krmilnik v HA (neobvezno)", {required: false})}
        </fieldset>
        <fieldset disabled={busy || loading || !loaded}>
          <legend>Ventili ({form.stations.length}/100)</legend>
          <p>Uporabi iste oznake ventilov kot pri povezavah gredic. Senzor delovanja je ločen od stikala za omogočanje ventila.</p>
          {form.stations.map((station, index) => <fieldset key={index} className="planning-form">
            <legend>Ventil {index + 1}</legend>
            {[["entity", "Ventil v HA"], ["running_entity", "Senzor delovanja v HA"], ["pressure_bar", "Tlak (bar)"], ["max_run_seconds", "Najdaljše odprtje (s)"]].map(([key, label]) =>
              <label key={key}>{label}<input required maxLength={150} type={key === "pressure_bar" || key === "max_run_seconds" ? "number" : "text"}
                min={key === "pressure_bar" ? 0.1 : key === "max_run_seconds" ? 30 : undefined}
                max={key === "pressure_bar" ? form.max_pressure_bar || 999.9 : key === "max_run_seconds" ? 86400 : undefined}
                step={key === "pressure_bar" ? 0.1 : key === "max_run_seconds" ? 1 : undefined}
                value={station[key]} onChange={e => change("stations", form.stations.map((row, i) => i === index ? {...row, [key]: e.target.value} : row))}/></label>)}
            <button type="button" className="secondary-button" onClick={() => change("stations", form.stations.filter((_, i) => i !== index))}>ODSTRANI VENTIL {index + 1}</button>
          </fieldset>)}
          <button type="button" className="secondary-button" disabled={form.stations.length >= 100} onClick={() => change("stations", [...form.stations, {entity: "", running_entity: "", pressure_bar: "", max_run_seconds: "3600"}])}>DODAJ VENTIL</button>
        </fieldset>
        <p>P024 mora biti OFF, inverter pa vključen tudi ob odvzetem dovoljenju motorja. Potrebna je fizična varnostna vezava, ki odvzame dovoljenje tudi ob izpadu HA. Čas odprtja vključuje 15-sekundno rezervo za ustavljanje.</p>
        <label className="check-label"><input type="checkbox" disabled={busy || loading || !loaded} checked={form.commissioned} onChange={e => change("commissioned", e.target.checked)}/> Potrjujem opravljen lokalni preizkus vezave, tlaka, P024 in izpadov povezav.</label>
        {dirty && <p>Neshranjene spremembe. Shranitev izključi integracijo; sprememba povezav ali omejitev zahteva nov paket HA in ponovno preverbo.</p>}
        <button className="secondary-button" disabled={busy || loading || !loaded || !dirty}>SHRANI NASTAVITVE</button>
      </form>
    </details>
    <details className="irrigation-section">
      <summary>Simulacija varnosti (brez naprav)</summary>
      <p>Preizkus predvidene logike ob izpadu WAN/Tailscale, signala ventila, prekoračitvi tlaka, suhem teku in nepotrjeni zaustavitvi motorja. Izvedba ničesar ne vklopi in ne preverja dejanske elektronike.</p>
      <button type="button" className="secondary-button" disabled={busy} onClick={simulateSafety}>ZAŽENI SIMULACIJO VARNOSTI</button>
      <button type="button" className="secondary-button" disabled={busy} onClick={simulateLocalLease}>PREVERI IZTEK LOKALNEGA DOVOLJENJA (SIMULACIJA)</button>
      {leaseDemo && <div role="status">
        <p><strong>Model lokalnega dovoljenja: {leaseDemo.passed_contract ? "skladen" : "neskladen"}.</strong> Fizični preizkus: NI OPRAVLJEN.</p>
        <ol>{leaseDemo.events.map((event, index) => <li key={index}>{event.event}
          {event.permission === false ? " · dovoljenje črpalke PREKLICANO" : event.permission === true ? " · dovoljenje (v modelu) aktivno" : ""}
          {event.replay_blocked ? " · podvojen ukaz zavrnjen" : ""}
          {event.reconnect_blocked ? " · obnovitev po izpadu zavrnjena" : ""}
        </li>)}</ol>
        <p>{leaseDemo.warning}</p>
      </div>}
      {safetySimulation && <div role="status">
        <p><strong>{safetySimulation.scenarios.filter(x=>x.passed_contract).length} / {safetySimulation.scenarios.length}</strong> predvidenih odzivov ustreza programskemu modelu. Fizični preizkus: <strong>NI OPRAVLJEN</strong>.</p>
        <ul>{safetySimulation.scenarios.map(result => <li key={result.scenario}>
          {result.scenario}: {result.passed_contract ? "model skladen" : "model ni skladen"}.
          Odvzem dovoljenja: {result.trace[1]?.permission ? "NE" : "DA"}.
          Končni model motorja: {result.trace.at(-1)?.measured_frequency_hz} Hz.
        </li>)}</ul>
        <p>{safetySimulation.scenarios[0]?.warning}</p>
      </div>}
    </details>
    <button type="button" className="secondary-button" disabled={busy || !saved || dirty} onClick={download}>PRENESI PAKET HOME ASSISTANT</button>
    <button type="button" className="secondary-button" disabled={busy || !haConfigured} onClick={readStatus}>PREBERI MERITVE IN ALARME</button>
    {!saved?.enabled && <button type="button" className="primary-button" disabled={busy || !saved?.commissioned || saved?.executor_topology !== "garden_local_ha" || dirty || !haConfigured} onClick={toggle}>VKLJUČI INVERTECH</button>}
    <p>Vključitev je mogoča samo za dejansko lokalni HA na vrtu z neodvisno fizično varnostno verigo. Domači HA prek Tailscale ni lokalni varnostni izvajalnik. Vključitev zahteva shranjene, lokalno preizkušene nastavitve in nameščen ustrezen paket HA. Napako ponastaviš lokalno v HA. Izključitev ni izklop v sili.</p>
    {snapshot && <article aria-label="Meritve Invertech"><h4>Posnetek meritev · {snapshot.at}</h4>
      <dl>{[["pressure_bar", "Tlak", "bar"], ["setpoint_bar", "Potrjeni nastavljeni tlak", "bar"], ["current_a", "Tok", "A"], ["frequency_hz", "Frekvenca", "Hz"], ["power_w", "Moč", "W"], ["status", "Stanje", ""], ["alarm_bits", "Alarmi (bitna maska)", ""]].map(([key, label, unit]) => <React.Fragment key={key}><dt>{label}</dt><dd>{key === "status" ? invertechState(snapshot.values[key]) : snapshot.values[key]} {unit}</dd></React.Fragment>)}</dl>
      <p>P024: {snapshot.values.eeprom_off ? "OFF" : "ON"}. {snapshot.values.alarm_bits ? "Prisoten je alarm." : "V posnetku ni aktivnih alarmov."}</p>
      <p>Posnetek se ne osvežuje samodejno in ni potrditev dejansko zalite vode.</p>
    </article>}
  </section>;
}
