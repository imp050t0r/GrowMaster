import test from "node:test";
import assert from "node:assert/strict";
import { barParts, harvestText, chartPosition, currentStart, monthStarts, timelineYears } from "./timelineDates.js";

const today = "2026-06-15";
const row = { status: "active", field_start: "2026-05-01", harvest_date: "2026-07-01", days_to_harvest: 16, first_harvest_on: null, free_from: "2026-07-11" };

test("days to harvest use Slovenian forms and flag delays only before picking", () => {
  const text = (days, first = null) => harvestText({ ...row, days_to_harvest: days, first_harvest_on: first });
  assert.deepEqual([1, 2, 5, 0, -1, -4].map((days) => text(days)), ["1 dan", "2 dneva", "5 dni", "danes", "zamuja 1 dan", "zamuja 4 dni"]);
  assert.equal(text(-4, "2026-06-12"), "žetev poteka");
  assert.equal(harvestText(null), "—");
});

test("growth and harvest are separate, touching parts", () => {
  const [growth, harvest] = barParts(row, "2026-01-01", today);
  assert.deepEqual([growth.kind, harvest.kind], ["active", "harvest"]);
  assert.ok(Math.abs(growth.left + growth.width - harvest.left) < 1e-9);
});

test("an unknown release date never invents a harvest period", () => {
  assert.deepEqual(barParts({ ...row, free_from: null }, "2026-01-01", today).map((p) => p.kind), ["active"]);
  const overdue = barParts({ ...row, harvest_date: "2026-06-10", free_from: null }, "2026-01-01", today);
  assert.ok(Math.abs(overdue[1].left + overdue[1].width - chartPosition(today, "2026-01-01")) < 1e-9);
});

test("bars are clipped to the year and hidden outside it", () => {
  const winter = { ...row, field_start: "2025-11-01", harvest_date: "2026-02-01", free_from: "2026-02-01" };
  assert.equal(barParts(winter, "2026-01-01", today)[0].left, 0);
  const [before] = barParts(winter, "2025-01-01", today);
  assert.equal(before.left + before.width, 100);
  assert.deepEqual(barParts(winter, "2027-01-01", today), []);
  assert.deepEqual(timelineYears([{ rows: [winter] }], today), [2025, 2026]);
});

test("the default chart spans the turn of the year", () => {
  assert.equal(currentStart("2026-12-29"), "2026-09-01");
  assert.equal(currentStart("2026-02-10"), "2025-11-01");
  const months = monthStarts("2026-09-01");
  assert.deepEqual([months.length, months[4], months[12]], [13, "2027-01-01", "2027-09-01"]);
});
