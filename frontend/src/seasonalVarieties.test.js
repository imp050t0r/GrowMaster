import test from "node:test";
import assert from "node:assert/strict";
import { monthList, rememberPicks, suggestedVariety } from "./seasonalVarieties.js";

const crop = { id: 7, varieties: [{ id: 1, name: "Prva" }, { id: 2, name: "Poletna" }] };

test("the form starts with the cultivar suggested for the sowing month", () => {
  assert.equal(suggestedVariety(crop, "2027-07-10").name, "Prva");
  rememberPicks({ location: "outdoor", crops: [{ crop_id: 7, by_month: { 7: 2 } }] });
  assert.equal(suggestedVariety(crop, "2027-07-10").name, "Poletna");
  assert.equal(suggestedVariety(crop, "2027-04-10").name, "Prva");
  assert.equal(suggestedVariety(crop, "2027-07-10", "tunnel").name, "Prva");
  assert.equal(suggestedVariety(undefined, ""), undefined);
  assert.equal(monthList([3, 5]), "mar, maj");
});
