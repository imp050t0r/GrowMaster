// Suggested cultivar per crop and month. It only fills the first choice in a form;
// the grower can always pick another one.
const picks = { outdoor: {}, protected: {} };

export function rememberPicks(report) {
  picks[report.location] = Object.fromEntries(report.crops.map((crop) => [String(crop.crop_id), crop.by_month]));
}

export function suggestedVariety(crop, date, location = "outdoor") {
  const varieties = crop?.varieties || [];
  const month = Number(String(date || "").slice(5, 7));
  const id = picks[location === "outdoor" ? "outdoor" : "protected"][String(crop?.id)]?.[String(month)];
  return varieties.find((variety) => variety.id === id) || varieties[0];
}

const MONTHS = ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "avg", "sep", "okt", "nov", "dec"];

export function monthList(months) {
  return months.map((month) => MONTHS[month - 1]).join(", ");
}
