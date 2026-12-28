// Pure helpers for the home screen; kept free of React so they can be tested with node.

const WEEKDAYS = ["ned.", "pon.", "tor.", "sre.", "čet.", "pet.", "sob."];

export function shortDate(value) {
  const [, month, day] = String(value || "").split("-").map(Number);
  return month && day ? `${day}. ${month}.` : "—";
}

export function dayLabel(value) {
  const [year, month, day] = String(value || "").split("-").map(Number);
  if (!year || !month || !day) return "—";
  return `${WEEKDAYS[new Date(year, month - 1, day).getDay()]}, ${day}. ${month}.`;
}

// Slovenian count forms: 1 opravilo, 2 opravili, 3–4 opravila, 5+ opravil.
export function countLabel(count, [one, two, few, many]) {
  const rest = count % 100;
  return `${count} ${rest === 1 ? one : rest === 2 ? two : rest === 3 || rest === 4 ? few : many}`;
}

export const TASK_FORMS = ["opravilo", "opravili", "opravila", "opravil"];
export const EVENT_LABELS = {
  sowing: "Setev", transplant: "Presajanje", planned_harvest: "Žetev",
  next_sowing: "Nova setev", delivery: "Dostava", task: "Opravilo",
};

export function splitEvents(events, today) {
  const todayEvents = [];
  const days = new Map();
  for (const event of events || []) {
    if (event.date === today) {
      // Today's tasks have their own rows with a finish button.
      if (event.type !== "task") todayEvents.push(event);
    } else if (event.date > today) {
      days.set(event.date, [...(days.get(event.date) || []), event]);
    }
  }
  return { todayEvents, week: [...days].map(([date, items]) => ({ date, items })) };
}

export function weatherDay(weather, date) {
  return (weather?.days || []).find((day) => day.date === date) || null;
}

export function weatherAlertDays(weather, today) {
  return (weather?.days || []).filter((day) => day.date >= today && day.alerts?.length);
}

// Rain and wind do not reach beds in a tunnel or greenhouse; frost can still matter there.
export function sowingWeatherWarnings(weather, date, location) {
  return (weatherDay(weather, date)?.alerts || [])
    .filter((alert) => location !== "protected" || alert.type === "frost")
    .map((alert) => alert.text);
}

export function defaultReviewKeys(suggestions) {
  return (suggestions || []).filter((item) => item.priority !== "low").map((item) => item.key);
}

// The next useful step for a task, so the same data is not looked up and typed again.
export function taskShortcut(task) {
  if (task.status === "completed") return null;
  if (task.task_type === "bed_planning") return "plan";
  if (["harvest_check", "harvest_followup"].includes(task.task_type) && task.planting_id) return "harvest";
  return null;
}
