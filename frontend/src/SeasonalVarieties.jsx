import React, { useEffect, useState } from "react";
import { cropLabel } from "./cropNames";
import { apiRequest } from "./platform";
import { monthList } from "./seasonalVarieties";

export function SeasonalVarieties({ crops, onChoose }) {
  const [location, setLocation] = useState("outdoor"), [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState(false), [report, setReport] = useState(null), [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setReport(null); setError("");
    apiRequest(`/api/planning/seasonal-varieties?location=${location}`)
      .then((data) => { if (current) setReport(data); }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [location, crops]);
  const text = query.trim().toLocaleLowerCase("sl");
  const byId = Object.fromEntries(crops.map((crop) => [crop.id, crop]));
  const label = (row) => (byId[row.crop_id] ? cropLabel(byId[row.crop_id]) : row.crop);
  const hasWanted = report?.crops.some((row) => row.wanted);
  const rows = (report?.crops || []).filter((row) => Object.values(row.seasons).some((list) => list.length)
    && (text ? label(row).toLocaleLowerCase("sl").includes(text) : showAll || !hasWanted || row.wanted));
  return <section className="panel" aria-label="Sorte po sezonah">
    <div className="section-heading"><div><p className="eyebrow">Sorte po sezonah</p><h2>Katera sorta za pomlad, poletje in jesen</h2></div></div>
    <p>GrowMaster med sortami iz baze najprej izbere tisto, za katero imaš seme v zalogi, nato po setvenem koledarju, odpornosti na vročino ali mraz in hitrosti. Klik na sorto jo prenese v obrazec spodaj. Zadnjo besedo imaš ti.</p>
    <div className="range-form">
      <label>Gojenje<select value={location} onChange={(e) => setLocation(e.target.value)}><option value="outdoor">Na prostem</option><option value="protected">Tunel ali rastlinjak</option></select></label>
      <label>Išči kulturo<input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="npr. rukola" /></label>
      {hasWanted && <button type="button" className="secondary-button" onClick={() => setShowAll(!showAll)}>{showAll ? "SAMO ISKANE KULTURE" : "VSE KULTURE"}</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {!report && !error && <p>Izbiram sorte …</p>}
    {report && !rows.length && <p>Ni zadetkov.</p>}
    {rows.length > 0 && <div className="season-varieties"><table>
      <thead><tr><th scope="col">Kultura</th>{report.seasons.map((season) => <th key={season.key} scope="col">{season.label}</th>)}</tr></thead>
      <tbody>{rows.map((row) => <tr key={row.crop_id}>
        <th scope="row">{label(row)}</th>
        {report.seasons.map((season) => {
          const [first, ...others] = row.seasons[season.key];
          return <td key={season.key} data-season={season.label}>{first ? <>
            <button type="button" className="link-choice" onClick={() => onChoose(row, first)}>{first.variety}</button>
            <small>{monthList(first.months)} · {first.maturity_days} dni{first.reasons.length ? ` · ${first.reasons.join(", ")}` : ""}</small>
            {others.length > 0 && <small>Druga izbira: {others.map((item) => item.variety).join(", ")}</small>}
          </> : <small>Ni primerne sorte</small>}</td>;
        })}
      </tr>)}</tbody></table></div>}
    <small>Odpornosti in koledarji sort so izhodišče iz kataloga. Pred nakupom preveri, ali je sorta pri prodajalcu na voljo.</small>
  </section>;
}
