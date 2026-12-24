import { cropLabel } from "./cropNames";
import React, {useState} from "react";
import {apiRequest} from "./platform";

const MONTHS = ["januar", "februar", "marec", "april", "maj", "junij", "julij", "avgust", "september", "oktober", "november", "december"];
export const LOCATIONS = [["", "Ni določeno"], ["outdoor", "Na prostem"], ["protected", "Tunel ali rastlinjak"]];

export function BedHistory({beds, crops, onChanged}) {
  const thisYear = new Date().getFullYear();
  const [selected, setSelected] = useState([]), [cropId, setCropId] = useState(""), [year, setYear] = useState(String(thisYear)), [month, setMonth] = useState("10");
  const [busy, setBusy] = useState(false), [message, setMessage] = useState(""), [error, setError] = useState("");
  async function run(task) {
    setBusy(true); setMessage(""); setError("");
    try {setMessage(await task());} catch (e) {setError(e.message);}
    try {await onChanged();} finally {setBusy(false);}
  }
  const put = (id, location) => apiRequest(`/api/beds/${id}/location`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({location: location || null})});
  function addCrop(event) {
    event.preventDefault();
    run(async () => (await apiRequest("/api/past-crops", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({bed_ids: selected, crop_id: Number(cropId), year: Number(year), month: Number(month)})})).message);
  }
  const allSelected = beds.length > 0 && selected.length === beds.length;
  return <section className="panel" aria-label="Kolobar in lokacija gredic">
    <div className="section-heading"><div><p className="eyebrow">Kolobar</p><h2>Pretekle kulture in lokacija</h2></div></div>
    <p className="muted">Vpiši, kaj je raslo pred uporabo GrowMasterja. Kolobar upošteva zadnja 4 leta. Vnosi vplivajo samo na kolobar, niso evidenca setve in niso del EKO izvoza.</p>
    <form onSubmit={addCrop}>
      <div className="planning-form">
        <label>Kultura<select required value={cropId} onChange={e => setCropId(e.target.value)}><option value="">Izberi kulturo</option>{crops.map(c => <option key={c.id} value={c.id}>{cropLabel(c)}</option>)}</select></label>
        <label>Leto<select value={year} onChange={e => setYear(e.target.value)}>{[0, 1, 2, 3, 4].map(n => <option key={n}>{thisYear - n}</option>)}</select></label>
        <label>Na gredici do<select value={month} onChange={e => setMonth(e.target.value)}>{MONTHS.map((name, i) => <option key={name} value={i + 1}>{name}</option>)}</select></label>
        <button className="primary-button" disabled={busy || !cropId || !selected.length}>DODAJ V KOLOBAR</button>
      </div>
      <fieldset className="bed-picker"><legend>Gredice ({selected.length})</legend>
        <label><input type="checkbox" checked={allSelected} onChange={() => setSelected(allSelected ? [] : beds.map(b => b.id))}/> Vse</label>
        {beds.map(b => <label key={b.id}><input type="checkbox" checked={selected.includes(b.id)} onChange={() => setSelected(selected.includes(b.id) ? selected.filter(id => id !== b.id) : [...selected, b.id])}/> {b.name}</label>)}
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    <details><summary>Lokacija gredic: na prostem ali v tunelu</summary>
      <p className="muted">Predlogi za gredico na prostem izpustijo sorte, ki so v izbranem mesecu primerne samo za tunel.</p>
      <div className="bed-picker">
        <button type="button" className="secondary-button" disabled={busy || !beds.length} onClick={() => run(async () => {for (const b of beds) await put(b.id, "outdoor"); return "Vse gredice so označene kot na prostem.";})}>VSE NA PROSTEM</button>
        {beds.map(b => <label key={b.id}>{b.name} <select aria-label={`Lokacija ${b.name}`} disabled={busy} value={b.location || ""} onChange={e => {const value = e.target.value; run(async () => (await put(b.id, value)).message);}}>{LOCATIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>)}
      </div>
    </details>
  </section>;
}

export function PastCrops({entries, onChanged}) {
  const [error, setError] = useState("");
  if (!entries?.length) return null;
  async function remove(entry) {
    if (!window.confirm(`Odstranim ${entry.crop} ${entry.year} iz kolobarja?`)) return;
    try {setError(""); await apiRequest(`/api/past-crops/${entry.id}`, {method: "DELETE"}); await onChanged();} catch (e) {setError(e.message);}
  }
  return <>{error && <p role="alert">{error}</p>}{entries.map(entry => <div className="history-row" key={`past-${entry.id}`}>
    <strong>{entry.crop}</strong><span>{MONTHS[entry.month - 1]} {entry.year} · naknadni vnos za kolobar <button type="button" className="text-button" onClick={() => remove(entry)}>Odstrani</button></span></div>)}</>;
}
