import test from "node:test";
import assert from "node:assert/strict";
import { plantLabel, plantText } from "./plantLabel.js";

test("the agronomic type leads and the cultivar stays visible", () => {
  const red = { crop: "Solata", variety: "Red Saladbowl", agronomic_type: "Hrastov list rdeč" };
  assert.deepEqual(plantLabel(red), { primary: "Solata → Hrastov list rdeč", secondary: "Sorta: Red Saladbowl" });
  assert.equal(plantText(red), "Solata → Hrastov list rdeč · Sorta: Red Saladbowl");
});

test("plants without a type or cultivar keep the plain label", () => {
  assert.deepEqual(plantLabel({ crop: "Rukola", variety: "Sylvetta", agronomic_type: null }), { primary: "Rukola", secondary: "Sorta: Sylvetta" });
  assert.equal(plantText({ crop: "Rukola", variety: "Sylvetta", agronomic_type: null }), "Rukola · Sylvetta");
  assert.equal(plantText({ crop: "Rukola", variety: null }), "Rukola");
});
