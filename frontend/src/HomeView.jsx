import React, { useEffect, useState } from "react";
import { apiRequest } from "./platform";
import { countLabel, dayLabel, EVENT_LABELS, shortDate, splitEvents, TASK_FORMS, taskShortcut, weatherAlertDays, weatherDay } from "./homePlan";

const degrees = (value) => `${Number(value).toLocaleString("sl-SI")} °C`;

export function TaskShortcut({ task, onPlan, onHarvest }) {
  const shortcut = taskShortcut(task);
  if (shortcut === "plan") return <button type="button" className="secondary-button" onClick={() => onPlan(task.bed_id)}>NAČRTUJ</button>;
  if (shortcut === "harvest") return <button type="button" className="secondary-button" onClick={() => onHarvest(task.planting_id)}>VPIŠI ŽETEV</button>;
  return null;
}

function HomeTask({ task, overdue = false, onFinish, onPlan, onHarvest }) {
  return <article className={`home-row${overdue ? " overdue" : ""}`}>
    <span className={`priority-dot ${task.priority}`} />
    <div><strong>{task.title}</strong><small>{[task.bed && `Gredica ${task.bed}`, overdue && `rok ${shortDate(task.due_date)}`].filter(Boolean).join(" · ") || "Splošno"}</small></div>
    <div className="home-row-actions">
      <TaskShortcut task={task} onPlan={onPlan} onHarvest={onHarvest} />
      <button type="button" className="secondary-button" onClick={() => onFinish(task)}>ZAKLJUČI</button>
    </div>
  </article>;
}

function EventRow({ event }) {
  return <article className="home-row">
    <span className={`event-type ${event.type}`}>{EVENT_LABELS[event.type] || "Dogodek"}</span>
    <div><strong>{event.title}</strong>{event.bed && <small>Gredica {event.bed}</small>}</div>
  </article>;
}

export function HomeView({ today, dashboard, beds, week, taskReview, selectedReviewKeys, toggleReviewSuggestion, selectAllReviewSuggestions, applyTaskReview, reviewApplying, openView, onAddTask, onFinishTask, onPlan, onHarvest }) {
  const [weather, setWeather] = useState(null);
  const [irrigation, setIrrigation] = useState(null);
  useEffect(() => {
    let closed = false;
    apiRequest("/api/weather").then((data) => { if (!closed) setWeather(data); }).catch(() => {});
    apiRequest("/api/irrigation/automatic-irrigation").then((data) => { if (!closed) setIrrigation(data); }).catch(() => {});
    return () => { closed = true; };
  }, []);

  if (!dashboard || !taskReview) return <section className="panel"><p className="empty-state">Pripravljam današnji pregled …</p></section>;

  const overdue = taskReview.overdue_tasks;
  const openTasks = dashboard.tasks.filter((task) => task.status !== "completed");
  const { todayEvents, week: weekDays } = splitEvents(week, today);
  const alerts = weatherAlertDays(weather, today);
  const todayWeather = weatherDay(weather, today);
  const emptyBeds = beds.filter((bed) => bed.status === "empty").length;
  const allSelected = taskReview.suggestions.length > 0 && selectedReviewKeys.length === taskReview.suggestions.length;
  const actions = { onFinish: onFinishTask, onPlan, onHarvest };
  const weatherLine = [
    todayWeather?.high_c != null && todayWeather?.low_c != null && `danes ${degrees(todayWeather.low_c)} do ${degrees(todayWeather.high_c)}`,
    ...(weather?.sensors || []).slice(0, 3).map((sensor) => `${sensor.name}: ${sensor.value.toLocaleString("sl-SI")} ${sensor.unit}`),
  ].filter(Boolean).join(" · ");

  return <>
    <section className="panel home-today">
      <div className="section-heading">
        <div><p className="eyebrow">Danes</p><h2>{dayLabel(today)}</h2></div>
        <button type="button" className="primary-button" onClick={onAddTask}>+ DODAJ</button>
      </div>

      {alerts.length > 0 && <div className="home-alert" role="status">
        <strong>Vreme zahteva pozornost</strong>
        {alerts.map((day) => <span key={day.date}>{day.date === today ? "danes" : dayLabel(day.date)}: {day.alerts.map((alert) => alert.text).join(", ")}</span>)}
      </div>}

      {overdue.length > 0 && <div className="home-group">
        <h3 className="home-overdue-title">Zamujeno: {countLabel(overdue.length, TASK_FORMS)}</h3>
        {overdue.slice(0, 5).map((task) => <HomeTask key={task.id} task={task} overdue {...actions} />)}
        {overdue.length > 5 && <button type="button" className="text-button" onClick={() => openView("tasks")}>POKAŽI VSA ZAMUJENA ({overdue.length}) →</button>}
      </div>}

      <div className="home-group">
        <h3>Za danes{dashboard.tasks_completed > 0 && <small> · {dashboard.tasks_completed} od {dashboard.tasks_total} opravljenih</small>}</h3>
        {openTasks.map((task) => <HomeTask key={task.id} task={task} {...actions} />)}
        {todayEvents.map((event, index) => <EventRow key={`${event.type}-${index}`} event={event} />)}
        {!openTasks.length && !todayEvents.length && <p className="muted">{dashboard.tasks_completed ? "Vse za danes je opravljeno." : "Za danes ni opravil."}</p>}
      </div>
    </section>

    <section className="panel">
      <div className="section-heading"><div><p className="eyebrow">Naslednjih 7 dni</p><h2>Ta teden</h2></div><button type="button" className="text-button" onClick={() => openView("planning")}>PLAN →</button></div>
      {weekDays.map((day) => <div className="home-group" key={day.date}>
        <h3>{dayLabel(day.date)}</h3>
        {day.items.map((event, index) => <EventRow key={`${event.type}-${index}`} event={event} />)}
      </div>)}
      {!weekDays.length && <p className="muted">Ni načrtovanih setev, žetev, dostav ali opravil.</p>}
      <div className="home-status">
        {irrigation && <button type="button" className="text-button" onClick={() => openView("irrigation")}>
          {irrigation.executor === "growmaster" ? "Samodejno zalivanje" : "Usklajevanje zalivanja s Home Assistantom"}: {irrigation.enabled ? `vključeno, po ${irrigation.run_after_local_time}` : "izključeno"} →
        </button>}
        {weather && (weather.available
          ? weatherLine && <span>Vreme: {weatherLine}</span>
          : weather.configured ? <span>{weather.message}</span>
            : <button type="button" className="text-button" onClick={() => openView("irrigation", "irrigation-connections")}>Vreme ni povezano. Poveži Home Assistant →</button>)}
      </div>
    </section>

    <section className="panel home-beds">
      <div><p className="eyebrow">Gredice</p><strong>Aktivne: {dashboard.active_beds} · Prazne: {emptyBeds}</strong>
        {dashboard.next_harvest && <small>Naslednja žetev: {dashboard.next_harvest.bed}, {dashboard.next_harvest.crop}, {shortDate(dashboard.next_harvest.expected_harvest_date)}</small>}</div>
      <div className="home-row-actions">
        <button type="button" className="secondary-button" onClick={() => openView("beds")}>ODPRI GREDICE</button>
        {emptyBeds > 0 && <button type="button" className="primary-button" onClick={() => onPlan(null)}>NAČRTUJ</button>}
      </div>
    </section>

    {/* The seed and sowing cards add themselves here, and only when they need attention. */}
    <div id="gm-home-cards" />

    {taskReview.suggestions.length > 0 && <section className="panel smart-review-panel">
      <div className="section-heading"><div><p className="eyebrow">Samodejni pregled</p><h2>Predlagana opravila</h2></div><button type="button" className="text-button" onClick={selectAllReviewSuggestions}>{allSelected ? "ODZNAČI VSE" : "IZBERI VSE"}</button></div>
      <div className="review-suggestion-list">
        {taskReview.suggestions.map((suggestion) => <label className="review-suggestion" key={suggestion.key}>
          <input type="checkbox" checked={selectedReviewKeys.includes(suggestion.key)} onChange={() => toggleReviewSuggestion(suggestion.key)} />
          <span className={`priority-dot ${suggestion.priority}`} />
          <span className="review-suggestion-main"><strong>{suggestion.title}</strong><small>{suggestion.bed ? `Gredica ${suggestion.bed} · ` : ""}{suggestion.stage} · rok {shortDate(suggestion.due_date)}</small><em>{suggestion.reason}</em></span>
        </label>)}
      </div>
      <div className="review-create-row"><small>{selectedReviewKeys.length ? `Izbrano: ${selectedReviewKeys.length}` : "Označi predloge, ki jih želiš dodati."}</small><button type="button" className="primary-button" disabled={!selectedReviewKeys.length || reviewApplying} onClick={applyTaskReview}>{reviewApplying ? "USTVARJAM …" : `DODAJ IZBRANO (${selectedReviewKeys.length})`}</button></div>
    </section>}
  </>;
}
