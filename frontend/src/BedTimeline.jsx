import React, { useEffect, useState } from "react";
import { apiRequest } from "./platform";
import { barParts, chartPosition, currentStart, freeText, fullDate, harvestText, monthStarts, STATUS, timelineYears } from "./timelineDates";
import "./bedTimeline.css";

const MONTHS = ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "avg", "sep", "okt", "nov", "dec"];
const LEGEND = [["active", "Raste"], ["planned", "Načrt"], ["harvest", "Žetev"], ["completed", "Zaključeno"]];
const name = (row) => `${row.crop} ${row.variety}`;

export function useBedTimeline(beds) {
  const [report, setReport] = useState(null), [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    setError("");
    apiRequest("/api/planning/bed-timeline").then((data) => { if (!cancelled) setReport(data); })
      .catch((e) => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; };
  }, [beds]);
  return { report, error };
}

function describe(row) {
  return `${name(row)} (${STATUS[row.status]}): na gredici od ${fullDate(row.field_start)}, žetev ${fullDate(row.first_harvest_on || row.harvest_date)}, prosta od: ${freeText(row)}`;
}

function Chart({ beds, today, onOpen }) {
  const years = timelineYears(beds, today);
  const [chosen, setChosen] = useState("");
  const start = years.includes(Number(chosen)) ? `${chosen}-01-01` : currentStart(today);
  const months = monthStarts(start), end = months.pop();
  return <div className="timeline">
    <div className="timeline-head">
      <ul className="timeline-legend">{LEGEND.map(([kind, label]) => <li key={kind}><i className={`timeline-bar ${kind}`} />{label}</li>)}</ul>
      <label>Obdobje <select value={chosen} onChange={(e) => setChosen(e.target.value)}><option value="">12 mesecev okrog danes</option>{years.map((y) => <option key={y}>{y}</option>)}</select></label>
    </div>
    <div className="timeline-scroll" tabIndex={0} role="group" aria-label={`Graf zasedenosti gredic od ${fullDate(start)}`}>
      <div className="timeline-row timeline-months" aria-hidden="true"><span /><div className="timeline-track">
        {months.map((month, i) => <span key={month} style={{ left: `${chartPosition(month, start)}%` }}>{MONTHS[Number(month.slice(5, 7)) - 1]}{(i === 0 || month.slice(5, 7) === "01") && ` ${month.slice(0, 4)}`}</span>)}
      </div></div>
      {beds.map((bed) => <div className="timeline-row" key={bed.id}>
        {onOpen ? <button type="button" className="text-button" onClick={() => onOpen(bed.id)}>{bed.name}</button> : <strong>{bed.name}</strong>}
        <div className="timeline-track">
          {months.slice(1).map((month) => <i className="timeline-grid" key={month} style={{ left: `${chartPosition(month, start)}%` }} />)}
          {bed.rows.flatMap((row) => barParts(row, start, today).map((part) =>
            <span key={`${row.source}-${row.id}-${part.kind}`} role="img" aria-label={describe(row)} title={describe(row)}
              className={`timeline-bar ${part.kind}`} style={{ left: `${part.left}%`, width: `${part.width}%` }}>
              {part.kind !== "harvest" && part.width > 9 && <b>{row.crop}</b>}
            </span>))}
          {today >= start && today < end && <i className="timeline-today" title={`Danes, ${fullDate(today)}`} style={{ left: `${chartPosition(today, start)}%` }} />}
        </div>
      </div>)}
    </div>
  </div>;
}

function Next({ bed, onPlan }) {
  if (!bed.next) return <>Ni načrta <button type="button" className="text-button" onClick={() => onPlan(bed.id)}>Načrtuj</button></>;
  return <>{name(bed.next)}, {fullDate(bed.next.field_start)}{bed.next.clash && " "}{bed.next.clash && <small className="timeline-warning">⚠ gredica takrat še ni prosta</small>}</>;
}

const HarvestDays = ({ row }) => <span className={harvestText(row).startsWith("zamuja") ? "timeline-warning" : ""}>{harvestText(row)}</span>;

const CsvButton = ({ Download, bed }) => <Download path={`/api/planning/bed-timeline.csv${bed ? `?bed_id=${bed.id}` : ""}`}
  filename={bed ? `GrowMaster_casovnica_${bed.name.replace(/[^\p{L}\p{N}_-]+/gu, "_")}.csv` : "GrowMaster_casovnica.csv"}>IZVOZI CSV</Download>;

export function BedTimeline({ report, error, onOpen, onPlan, Download }) {
  if (error) return <p role="alert">{error}</p>;
  if (!report) return <p>Nalaganje časovnice …</p>;
  if (!report.beds.length) return <p className="empty-state">Ni še nobene gredice.</p>;
  return <div className="timeline-view">
    <Chart beds={report.beds} today={report.today} onOpen={onOpen} />
    <div className="timeline-table"><table>
      <thead><tr><th>Gredica</th><th>Raste</th><th>Do žetve</th><th>Prosta od</th><th>Naslednja zasaditev</th></tr></thead>
      <tbody>{report.beds.map((bed) => <tr key={bed.id}>
        <th scope="row"><button type="button" className="text-button" onClick={() => onOpen(bed.id)}>{bed.name}</button></th>
        <td>{bed.current ? name(bed.current) : "prazna"}</td>
        <td><HarvestDays row={bed.current} /></td>
        <td>{bed.current ? freeText(bed.current) : "prosta"}</td>
        <td><Next bed={bed} onPlan={onPlan} /></td>
      </tr>)}</tbody>
    </table></div>
    <CsvButton Download={Download} />
  </div>;
}

export function BedTimelineDetail({ report, error, bedId, onPlan, Download }) {
  const bed = report?.beds.find((item) => item.id === bedId);
  if (error) return <p role="alert">{error}</p>;
  if (!bed) return null;
  return <section className="timeline-view" aria-label={`Časovnica gredice ${bed.name}`}>
    <h3>Časovnica</h3>
    <p>{bed.current ? <>Raste: <strong>{name(bed.current)}</strong> · do žetve: <HarvestDays row={bed.current} /></> : "Gredica je prazna"} · Naslednje: <Next bed={bed} onPlan={onPlan} /></p>
    {bed.rows.length > 0 && <>
      <Chart beds={[bed]} today={report.today} />
      <div className="timeline-table"><table>
        <thead><tr><th>Kultura</th><th>Setev</th><th>Presajanje</th><th>Žetev</th><th>Do žetve</th><th>Prosta od</th><th>Stanje</th></tr></thead>
        <tbody>{bed.rows.map((row) => <tr key={`${row.source}-${row.id}`}>
          <th scope="row">{name(row)}</th><td>{fullDate(row.sowing_date)}</td><td>{fullDate(row.transplant_date)}</td>
          <td>{fullDate(row.first_harvest_on || row.harvest_date)}</td><td><HarvestDays row={row} /></td><td>{freeText(row)}</td><td>{STATUS[row.status]}</td>
        </tr>)}</tbody>
      </table></div>
      <CsvButton Download={Download} bed={bed} />
    </>}
  </section>;
}
