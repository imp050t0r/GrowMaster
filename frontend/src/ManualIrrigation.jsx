import React, {useEffect, useState} from "react";
import {apiRequest} from "./platform";

export function ManualIrrigation({onAutomaticChange}) {
  const [data,setData]=useState(null), [error,setError]=useState(""), [busy,setBusy]=useState(false);
  const [station,setStation]=useState(""), [pressure,setPressure]=useState(""), [seconds,setSeconds]=useState("120");
  function accept(value) {setData(value); onAutomaticChange(value.automatic);}
  useEffect(() => {
    let closed=false;
    const refresh=()=>apiRequest("/api/irrigation/manual-irrigation").then(value=>{if(!closed)setData(value);}).catch(e=>{if(!closed)setError(e.message);});
    refresh(); const timer=window.setInterval(refresh,10000);
    return ()=>{closed=true;window.clearInterval(timer);};
  }, []);
  async function action(name) {
    setBusy(true);setError("");
    try {accept(await apiRequest(`/api/irrigation/manual-irrigation/${name}`,{method:"POST", ...(name==="start"?{body:JSON.stringify({station,pressure_bar:Number(pressure),run_seconds:Number(seconds)})}:{})}));}
    catch(e){setError(e.message);}finally{setBusy(false);}
  }
  const config=data?.config, session=data?.session, active=session?.active;
  const selected=config?.stations?.[station];
  const labels={pending:"Zahtevek pripravljen",submitted:"Oddano lokalnemu izvajalniku",uncertain:"Izvedba ni potrjena",blocked:"Zagon blokiran",stop_requested:"Ustavitev zahtevana",stop_uncertain:"Ustavitev ni potrjena"};
  return <section id="irrigation-manual" className="irrigation-automation irrigation-section" aria-label="Ročno zalivanje">
    <h3>Ročno zalivanje</h3>
    <p>Izberi konfiguriran ventil. GrowMaster izključi avtomatiko, lokalni HA pa uporabi iste zaščite tlaka, P024 in ventilov. Čas vključuje 15-sekundno rezervo za ustavljanje. Prosti zagon črpalke brez nadzorovanega ventila ni omogočen.</p>
    {config?.executor_topology !== "garden_local_ha" && <p role="status">Ročni zagon je blokiran: HA je doma oziroma lokalni varnostni izvajalnik na vrtu še ni preverjen. Shranjene nastavitve Waveshare ne omogočijo črpalke.</p>}
    {error&&<p role="alert">{error}</p>}
    <form onSubmit={e=>{e.preventDefault();if(window.confirm(`Zaženem ročno zalivanje ${station} pri ${pressure} bar za največ ${seconds} sekund? Avtomatika bo izključena.`))action("start");}}>
      <fieldset disabled={busy||active||!config?.enabled||config?.executor_topology!=="garden_local_ha"} className="planning-form">
        <legend>Omejen ročni zagon</legend>
        <label>Ventil<select required value={station} onChange={e=>{setStation(e.target.value);setPressure(String(config.stations[e.target.value]?.pressure_bar??""));}}><option value="">Izberi ventil</option>{Object.keys(config?.stations||{}).map(id=><option key={id} value={id}>{id}</option>)}</select></label>
        <label>Tlak (bar)<input required type="number" min="0.1" max={selected?Math.min(selected.pressure_bar,config.max_pressure_bar):0} step="0.1" value={pressure} onChange={e=>setPressure(e.target.value)}/></label>
        <label>Najdaljše odprtje (sekunde)<input required type="number" min="30" max={selected?.max_run_seconds||30} step="1" value={seconds} onChange={e=>setSeconds(e.target.value)}/></label>
        <button type="submit" className="primary-button" disabled={!selected}>ZAŽENI ROČNO ZALIVANJE</button>
      </fieldset>
    </form>
    {!config?.enabled&&<p>Najprej shrani, lokalno preizkusi in omogoči integracijo Invertech spodaj.</p>}
    {active&&<div role="status"><p>Ročni način: <strong>{labels[session.status]||session.status}</strong>. {session.note}</p>
      <p>{session.expires_at>Date.now()/1000?`Dovoljenje velja največ do ${new Date(session.expires_at*1000).toLocaleTimeString()}.`:"Dovoljenje je poteklo ali preklicano; dejansko mirovanje še preveri."} Avtomatika ostane izključena.</p>
      <button type="button" className="danger-button" disabled={busy} onClick={()=>action("stop")}>USTAVI ROČNO ZALIVANJE</button>
      <button type="button" className="secondary-button" disabled={busy} onClick={()=>action("finish")}>PREVERI MIROVANJE IN ZAKLJUČI ROČNI NAČIN</button>
      <p>Ustavitev prek omrežja ni izklop v sili. Po prekinitvi lokalno preveri in sprosti blokado HA. Avtomatiko nato vključi posebej; prekinjeni zagon se ne ponovi.</p>
    </div>}
    <details id="irrigation-history" className="irrigation-section"><summary>Zgodovina zalivanja</summary>
      <p>Zapisi pomenijo oddane zahtevke, ne potrjene količine vode. Izračuni in vodna bilanca ostanejo pri izbrani gredici.</p>
      <h4>Ročni zahtevki</h4>
      {!(data?.history?.length||active)&&<p>Ni ročnih zahtevkov.</p>}
      <ul>{[...(data?.history||[]),...(active?[session]:[])].map((item,i)=><li key={i}>{new Date(item.started_at).toLocaleString()} · {labels[item.status]||item.status}{Object.values(item.runs||{}).map(run=><span key={run.station}> · {run.station} · {run.pressure_bar} bar · {run.run_seconds} s</span>)}</li>)}</ul>
      <h4>Samodejni zahtevki</h4><ul>{data?.automatic?.last_runs?.map((run,i)=><li key={i}>{run.started_at||run.day} · {run.station} · {run.status} · {run.run_seconds} s</li>)}</ul>
    </details>
  </section>;
}
