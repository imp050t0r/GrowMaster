// Pure helpers for the bed timeline; kept free of React so they can be tested with node.
import { countLabel, shortDate } from "./homePlan.js";

const DAY = 86400000;
const DAYS = ["dan", "dneva", "dni", "dni"];
const dayNumber = (value) => Date.parse(`${value}T00:00:00Z`) / DAY;

export const STATUS = { completed: "zaključeno", active: "raste", planned: "načrt" };

export function fullDate(value) {
  return value ? `${shortDate(value)} ${value.slice(0, 4)}` : "—";
}

export function harvestText(row) {
  if (!row || row.status === "completed") return "—";
  if (row.first_harvest_on) return "žetev poteka";
  if (row.days_to_harvest < 0) return `zamuja ${countLabel(-row.days_to_harvest, DAYS)}`;
  return row.days_to_harvest === 0 ? "danes" : countLabel(row.days_to_harvest, DAYS);
}

export function freeText(row) {
  return row.free_from ? fullDate(row.free_from) : "ni določeno";
}

// First days of 13 consecutive months: 12 columns and the end of the chart.
export function monthStarts(start) {
  const [year, month] = start.split("-").map(Number);
  return Array.from({ length: 13 }, (_, i) => new Date(Date.UTC(year, month - 1 + i, 1)).toISOString().slice(0, 10));
}

// The default chart starts three months back, so the next plantings stay visible at the end of the year.
export const currentStart = (today) => {
  const [year, month] = today.split("-").map(Number);
  return new Date(Date.UTC(year, month - 4, 1)).toISOString().slice(0, 10);
};

// Position of a date inside the 12 months from start, in percent.
export function chartPosition(value, start) {
  const from = dayNumber(start);
  return ((dayNumber(value) - from) / (dayNumber(monthStarts(start)[12]) - from)) * 100;
}

// First harvest is not bed release: harvest is a separate part, and an unknown end stops at the last known date.
export function barParts(row, start, today) {
  const later = (a, b) => (a > b ? a : b);
  let parts;
  if (row.status === "completed") {
    parts = [["completed", row.field_start, row.free_from || row.harvest_date]];
  } else {
    const harvest = later(row.first_harvest_on || row.harvest_date, row.field_start);
    const end = row.free_from || (row.status === "active" ? later(today, harvest) : harvest);
    parts = [[row.status, row.field_start, harvest], ["harvest", harvest, end]];
  }
  return parts.map(([kind, from, to]) => {
    const left = Math.max(0, chartPosition(from, start));
    return { kind, left, width: Math.min(100, chartPosition(to, start)) - left };
  }).filter((part) => part.width > 0);
}

export function timelineYears(beds, today) {
  const years = new Set([Number(today.slice(0, 4))]);
  for (const row of beds.flatMap((bed) => bed.rows)) {
    const last = Number((row.free_from || row.harvest_date).slice(0, 4));
    for (let year = Number(row.field_start.slice(0, 4)); year <= last; year += 1) years.add(year);
  }
  return [...years].sort((a, b) => a - b);
}
