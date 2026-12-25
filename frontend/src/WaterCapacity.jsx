import React, {useEffect, useState} from "react";
import {apiRequest} from "./platform";
import {applyToAllBeds,duration,emptyPipe,newPipeId,settingsPayload} from "./waterCapacity";

const statusText={run:"Zalivanje",hold:"Vode je dovolj",blocked:"Ni pripravljeno"};
const fresh=result=>({...result.settings,pump_flow_m3_h:result.settings.pump_flow_m3_h??"4.5",pressure_bar:result.settings.pressure_bar??"2"});

function TestPlan({plan}) {
  const names=Object.fromEntries(plan.rows.map(row=>[row.key,row.beds.join(" + ")]));
  return <div role="status">
    <p><strong>Test: OpenSprinklerju ni bil poslan noben ukaz.</strong> {plan.day} · {plan.source==="equal"?"enak čas za vse gredice":"časi iz Smart Irrigation"}</p>
    {plan.reasons.map(reason=><p key={reason}>{reason}</p>)}
    {plan.steps.length>0&&<>
      <p>Začetek ob {plan.start_time}, konec ob {plan.steps.at(-1).clock_end.slice(0,5)} · skupaj <strong>{duration(plan.total_seconds)}</strong> (po en ventil: {duration(plan.one_by_one_seconds)}) · {plan.total_litres} l vode.</p>
      <p>Vsi ventili hkrati bi potrebovali {plan.all_at_once_l_min} l/min, na voljo je {plan.available_l_min} l/min.</p>
      <div className="water-table"><table><thead><tr><th>Čas</th><th>Odprti ventili</th><th>Poraba</th></tr></thead>
        <tbody>{plan.steps.map(step=><tr key={step.start}><td>{step.clock}–{step.clock_end}</td><td>{step.keys.map(key=>names[key]).join(", ")}</td><td>{step.flow_l_min} l/min</td></tr>)}</tbody></table></div>
    </>}
    {!plan.steps.length&&!plan.reasons.length&&<p>Danes se ne bi odprl noben ventil.</p>}
    <div className="water-table"><table><thead><tr><th>Gredica</th><th>Stanje</th><th>Čas</th><th>Pretok</th><th>Smart Irrigation</th></tr></thead>
      <tbody>{plan.rows.map(row=><tr key={row.key}><td>{row.beds.join(" + ")}</td>
        <td>{statusText[row.status]}{[...row.reasons,...row.warnings].map(text=><small key={text}>{text}</small>)}</td>
        <td>{row.status==="run"?duration(row.seconds):"–"}</td><td>{row.flow_l_min==null?"–":`${row.flow_l_min} l/min`}</td>
        <td>{row.readings.length?row.readings.map(item=><span key={item.entity}>{item.error||`${item.seconds} s${item.throughput_l_min==null?"":` pri ${item.throughput_l_min} l/min`}`}<small>{item.entity}</small></span>):"–"}</td></tr>)}</tbody></table></div>
  </div>;
}

export function WaterCapacity({beds,onSaved}) {
  const [data,setData]=useState(null),[form,setForm]=useState(null),[dirty,setDirty]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState("");
  const [source,setSource]=useState("equal"),[minutes,setMinutes]=useState("10"),[plan,setPlan]=useState(null),[log,setLog]=useState(null);
  useEffect(()=>{let closed=false;apiRequest("/api/irrigation/hydraulics").then(result=>{if(closed)return;setData(result);setForm(old=>old||fresh(result));}).catch(e=>{if(!closed)setError(e.message);});return()=>{closed=true;};},[beds]);
  if(!form)return <article id="irrigation-water" className="irrigation-section">{error?<p role="alert">{error}</p>:<p>Nalagam podatke o vodi …</p>}</article>;
  const change=next=>{setForm({...form,...next});setDirty(true);setPlan(null);setMessage("");};
  const changePipe=(id,next)=>change({pipes:form.pipes.map(pipe=>pipe.id===id?{...pipe,...next}:pipe)});
  const changeBed=(id,next)=>change({beds:{...form.beds,[id]:{lines:"",length_m:"",...form.beds[id],...next}}});
  async function run(action) {setBusy(true);setError("");setMessage("");try{await action();}catch(e){setError(e.message);}finally{setBusy(false);}}
  const save=event=>{event.preventDefault();run(async()=>{
    const result=await apiRequest("/api/irrigation/hydraulics",{method:"PUT",body:JSON.stringify(settingsPayload(form))});
    setData(result);setForm(fresh(result));setDirty(false);setPlan(null);setMessage("Shranjeno. Noben ventil ni bil odprt.");onSaved?.();});};
  const test=()=>run(async()=>setPlan(await apiRequest(`/api/irrigation/hydraulics/test-plan?source=${source}&minutes=${Number(minutes)||10}`)));
  const showLog=()=>run(async()=>setLog((await apiRequest("/api/irrigation/hydraulics/test-log")).plans));
  const pipeField=(pipe,key,label,optional=false,placeholder="")=><label>{label}<input type="number" step="any" min="0.01" required={!optional} placeholder={placeholder} value={pipe[key]??""} onChange={e=>changePipe(pipe.id,{[key]:e.target.value})}/></label>;
  const first=data.beds.find(bed=>form.beds[bed.bed_id]?.pipe_id);
  return <article id="irrigation-water" className="irrigation-section water-capacity" aria-label="Voda, cevi in testni način">
    <h3>Voda, cevi in testni način</h3>
    <p>GrowMaster iz črpalke in cevi izračuna, koliko ventilov je lahko odprtih hkrati. Ko se en ventil zapre, odpre naslednjega, za katerega je dovolj vode.</p>
    <form onSubmit={save}>
      <h4>1. Črpalka</h4>
      <div className="planning-form">
        <label>Pretok črpalke pri delovnem tlaku (m³/h)<input type="number" step="any" min="0.01" max="500" required value={form.pump_flow_m3_h??""} onChange={e=>change({pump_flow_m3_h:e.target.value})}/></label>
        <label>Tlak za frekvenčnikom (bar)<input type="number" step="any" min="0.1" max="10" required value={form.pressure_bar??""} onChange={e=>change({pressure_bar:e.target.value})}/></label>
        <label>Rezerva (%)<input type="number" step="1" min="0" max="60" required value={form.reserve_pct} onChange={e=>change({reserve_pct:e.target.value})}/></label>
        <label>Največ odprtih ventilov hkrati<input type="number" step="1" min="1" max="72" required value={form.max_open_valves} onChange={e=>change({max_open_valves:e.target.value})}/></label>
      </div>
      <p>Število ventilov omejuje tudi napajalnik OpenSprinklerja. Preveri njegov tok in tok enega ventila.</p>
      <h4>2. Vrste namakalnih cevi</h4>
      <p>Podatki so na cevi ali v katalogu proizvajalca. Enako lahko vpišeš pršilce: razmik med njimi in pretok enega.</p>
      {form.pipes.map(pipe=><fieldset key={pipe.id}><legend>{pipe.name||"Nova cev"}</legend><div className="planning-form">
        <label>Ime<input required maxLength={80} placeholder="npr. Kapljični trak 20 cm" value={pipe.name} onChange={e=>changePipe(pipe.id,{name:e.target.value})}/></label>
        {pipeField(pipe,"emitter_spacing_cm","Razmik med kapljači (cm)")}
        {pipeField(pipe,"emitter_flow_l_h","Pretok kapljača (l/h)")}
        {pipeField(pipe,"rated_pressure_bar","Tlak, pri katerem velja pretok (bar)")}
        {pipeField(pipe,"max_pressure_bar","Največji tlak cevi (bar)",true)}
        {pipeField(pipe,"regulator_bar","Regulator pred cevjo (bar)",true,"brez")}
        <label className="water-check"><input type="checkbox" checked={pipe.pressure_compensating} onChange={e=>changePipe(pipe.id,{pressure_compensating:e.target.checked})}/> Tlačno kompenzirana (PC)</label>
        <button type="button" className="secondary-button" onClick={()=>change({pipes:form.pipes.filter(item=>item.id!==pipe.id),beds:Object.fromEntries(Object.entries(form.beds).filter(([,bed])=>bed.pipe_id!==pipe.id))})}>ODSTRANI CEV</button>
      </div></fieldset>)}
      <button type="button" className="secondary-button" onClick={()=>change({pipes:[...form.pipes,{...emptyPipe,id:newPipeId(form.pipes)}]})}>DODAJ VRSTO CEVI</button>
      <h4>3. Cevi na gredicah</h4>
      {!form.pipes.length?<p>Najprej dodaj vrsto cevi.</p>:!data.beds.length?<p>Najprej dodaj gredice.</p>:<>
        <div className="water-table"><table><thead><tr><th>Gredica</th><th>Cev</th><th>Število cevi</th><th>Dolžina ene (m)</th><th>Poraba</th></tr></thead>
          <tbody>{data.beds.map(bed=>{const chosen=form.beds[bed.bed_id]||{};return <tr key={bed.bed_id}><td>{bed.bed}</td>
            <td><select aria-label={`Cev na gredici ${bed.bed}`} value={chosen.pipe_id||""} onChange={e=>changeBed(bed.bed_id,{pipe_id:e.target.value,length_m:chosen.length_m||String(bed.length_m)})}><option value="">Ni izbrana</option>{form.pipes.map(pipe=><option key={pipe.id} value={pipe.id}>{pipe.name||"Nova cev"}</option>)}</select></td>
            <td><input aria-label={`Število cevi na gredici ${bed.bed}`} type="number" min="1" max="50" step="1" disabled={!chosen.pipe_id} required={Boolean(chosen.pipe_id)} value={chosen.lines??""} onChange={e=>changeBed(bed.bed_id,{lines:e.target.value})}/></td>
            <td><input aria-label={`Dolžina cevi na gredici ${bed.bed}`} type="number" min="0.1" max="1000" step="any" disabled={!chosen.pipe_id} required={Boolean(chosen.pipe_id)} value={chosen.length_m??""} onChange={e=>changeBed(bed.bed_id,{length_m:e.target.value})}/></td>
            <td>{dirty?"shrani za izračun":bed.flow_l_min!=null?`${bed.flow_l_min} l/min`:bed.problem}</td></tr>;})}</tbody></table></div>
        {first&&<button type="button" className="secondary-button" onClick={()=>{setForm(applyToAllBeds(form,data.beds,form.beds[first.bed_id]));setDirty(true);setPlan(null);setMessage("");}}>UPORABI CEVI GREDICE {first.bed} NA VSEH</button>}
      </>}
      <label className="water-check"><input type="checkbox" checked={form.daily_test} onChange={e=>change({daily_test:e.target.checked})}/> Vsak dan ob uri zalivanja shrani testni načrt</label>
      <button className="primary-button" disabled={busy}>SHRANI VODO IN CEVI</button>
    </form>
    {!dirty&&data.available_l_min!=null&&<p>Na voljo: <strong>{data.available_l_min} l/min</strong> z upoštevano rezervo. Vse gredice skupaj: <strong>{data.total_flow_l_min} l/min</strong>.</p>}
    <h4>4. Testni način</h4>
    <p>Pokaže, kaj bi GrowMaster poslal OpenSprinklerju. Iz Home Assistanta samo bere in ne odpre nobenega ventila.</p>
    <div className="planning-form">
      <label>Časi zalivanja<select value={source} onChange={e=>{setSource(e.target.value);setPlan(null);}}><option value="equal">Enak čas za vse gredice</option><option value="smart_irrigation">Iz Smart Irrigation</option></select></label>
      {source==="equal"&&<label>Minut na gredico<input type="number" min="1" max="240" value={minutes} onChange={e=>{setMinutes(e.target.value);setPlan(null);}}/></label>}
      <button type="button" className="primary-button" disabled={busy||dirty} onClick={test}>ZAŽENI TEST</button>
      <button type="button" className="secondary-button" disabled={busy} onClick={showLog}>SHRANJENI DNEVNI TESTI</button>
    </div>
    {dirty&&<p>Najprej shrani spremembe.</p>}
    {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
    {plan&&<TestPlan plan={plan}/>}
    {log&&(log.length?log.map(item=><details key={item.day}><summary>{item.day} · {item.rows.filter(row=>row.status==="run").length} ventilov · {duration(item.total_seconds)}</summary><TestPlan plan={item}/></details>):<p>Shranjenih dnevnih testov še ni.</p>)}
  </article>;
}
