import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("../public/pos.js", import.meta.url), "utf8");
const QUEUE = "growmaster:pos:queue";
const REFUSED = "growmaster:pos:refused";
const sale = (id) => ({ id, sale_date: "2026-12-01", payment_method: "cash", items: [{ harvest_id: 1, quantity_kg: 2, price_per_kg_eur: 3 }] });

// Runs the real till script with a minimal page; `answer(event id)` is the server's status, or null when it is unreachable.
async function openTill(stored, answer) {
  const storage = new Map(Object.entries(stored).map(([key, value]) => [key, JSON.stringify(value)]));
  const elements = {};
  const element = () => ({ value: "", dataset: {}, style: {}, classList: { toggle() {}, add() {}, remove() {} }, handlers: {}, addEventListener(type, fn) { this.handlers[type] = fn; }, appendChild() {}, querySelectorAll: () => [], showModal() {}, close() {} });
  const sent = [];
  const reply = (status, body) => ({ ok: status < 300, status, json: async () => body });
  runInNewContext(source, {
    localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    document: { getElementById: (id) => (elements[id] ??= element()), createElement: element, querySelector: element, querySelectorAll: () => [] },
    window: { addEventListener() {} }, location: { protocol: "https:" }, navigator: { onLine: true },
    crypto: globalThis.crypto, Headers, setTimeout() {}, setInterval() {}, confirm: () => true,
    fetch: async (path, options = {}) => {
      if (options.method !== "POST") return reply(200, []);
      const id = JSON.parse(options.body).client_event_id;
      sent.push(id);
      const status = answer(id);
      if (status === null) throw new TypeError("Failed to fetch");
      return reply(status, status < 300 ? {} : { detail: "Dan je že zaključen." });
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  const read = (key) => JSON.parse(storage.get(key) ?? "[]");
  return { sent, elements, queue: () => read(QUEUE).map((x) => x.id), refused: () => read(REFUSED) };
}

test("a refused sale is set aside and later sales are still sent", async () => {
  const till = await openTill({ [QUEUE]: [sale("closed-day"), sale("next")] }, (id) => (id === "closed-day" ? 409 : 201));
  assert.deepEqual(till.sent, ["closed-day", "next"]);
  assert.deepEqual(till.queue(), []);
  assert.deepEqual(till.refused().map((x) => [x.id, x.error]), [["closed-day", "Dan je že zaključen."]]);
  assert.equal(till.elements.refusedOpen.hidden, false);
  till.elements.refusedOpen.handlers.click();
  assert.match(till.elements.workBody.innerHTML, /2026-12-01 · PRODAJA · gotovina · 6,00 €/);
});

test("connection, sign-in, licence and server errors keep every sale waiting", async () => {
  for (const status of [null, 401, 402, 403, 429, 500, 502]) {
    const till = await openTill({ [QUEUE]: [sale("first"), sale("second")] }, () => status);
    assert.deepEqual(till.queue(), ["first", "second"], `status ${status}`);
    assert.deepEqual(till.refused(), [], `status ${status}`);
  }
});

test("a refused sale can be sent again under the same event id", async () => {
  const till = await openTill({ [REFUSED]: [{ ...sale("late"), error: "x" }] }, () => 201);
  const button = { dataset: { refusedRetry: "late" } };
  till.elements.workBody.querySelectorAll = (selector) => (selector === "[data-refused-retry]" ? [button] : []);
  till.elements.refusedOpen.handlers.click();
  await button.onclick();
  assert.deepEqual(till.sent, ["late"]);
  assert.deepEqual([till.queue(), till.refused()], [[], []]);
});
