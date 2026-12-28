import test from "node:test";
import assert from "node:assert/strict";
import { countLabel, dayLabel, defaultReviewKeys, shortDate, sowingWeatherWarnings, splitEvents, TASK_FORMS, taskShortcut, weatherAlertDays } from "./homePlan.js";

const weather = { days: [
  { date: "2026-12-29", alerts: [{ type: "frost", text: "zmrzal" }, { type: "rain", text: "dež" }] },
  { date: "2026-12-30", alerts: [] },
] };

test("dates and counts use Slovenian forms", () => {
  assert.equal(shortDate("2026-10-04"), "4. 10.");
  assert.equal(dayLabel("2026-12-28"), "pon., 28. 12.");
  assert.equal(shortDate(null), "—");
  assert.deepEqual([0, 1, 2, 3, 5, 11, 101, 102].map((n) => countLabel(n, TASK_FORMS)),
    ["0 opravil", "1 opravilo", "2 opravili", "3 opravila", "5 opravil", "11 opravil", "101 opravilo", "102 opravili"]);
});

test("today and the coming week are separated", () => {
  const result = splitEvents([
    { date: "2026-12-28", type: "task" }, { date: "2026-12-28", type: "sowing" },
    { date: "2026-12-29", type: "task" }, { date: "2026-12-29", type: "delivery" }], "2026-12-28");
  assert.deepEqual(result.todayEvents.map((item) => item.type), ["sowing"]);
  assert.deepEqual(result.week.map((day) => [day.date, day.items.length]), [["2026-12-29", 2]]);
});

test("weather warnings respect the date and a protected bed", () => {
  assert.deepEqual(sowingWeatherWarnings(weather, "2026-12-29", "outdoor"), ["zmrzal", "dež"]);
  assert.deepEqual(sowingWeatherWarnings(weather, "2026-12-29", "protected"), ["zmrzal"]);
  assert.deepEqual(sowingWeatherWarnings(null, "2026-12-29"), []);
  assert.deepEqual(weatherAlertDays(weather, "2026-12-28").map((day) => day.date), ["2026-12-29"]);
  assert.deepEqual(weatherAlertDays(weather, "2026-12-30"), []);
});

test("low-priority suggestions are not preselected", () => {
  assert.deepEqual(defaultReviewKeys([{ key: "a", priority: "low" }, { key: "b", priority: "high" }]), ["b"]);
});

test("tasks lead to the matching next step", () => {
  assert.equal(taskShortcut({ task_type: "bed_planning", status: "planned" }), "plan");
  assert.equal(taskShortcut({ task_type: "harvest_check", planting_id: 3 }), "harvest");
  assert.equal(taskShortcut({ task_type: "harvest_check", planting_id: null }), null);
  assert.equal(taskShortcut({ task_type: "bed_planning", status: "completed" }), null);
});
