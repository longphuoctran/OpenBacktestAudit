// Tests how run.js loads Python: time limit, Stop, retry and clean-up. Needs Node 20 or later, no build.
//
//     node web/check_load.mjs
//
// The network, the worker and the clock are stand-ins, so nothing here waits. check_browser.cjs
// tests the same things with the real ones.
import assert from "node:assert/strict";
import { test } from "node:test";

let ticks = new Set(), workers = [], requests = [];
globalThis.location = { href: "http://localhost/index.html?x#y" };
globalThis.setInterval = (run) => { ticks.add(run); return run; };
globalThis.clearInterval = (run) => ticks.delete(run);
globalThis.fetch = (address, { signal } = {}) => new Promise((resolve, reject) => {
  requests.push({ address, signal, resolve, reject });
});
globalThis.Worker = class {
  constructor() { this.got = []; this.alive = true; workers.push(this); }
  postMessage(message) { this.got.push(message); }
  terminate() { this.alive = false; }
  say(data) { this.onmessage({ data }); }
};
const { prepare, runAudit, SILENCE, stop } = await import("./run.js");

const settle = () => new Promise((done) => setImmediate(done));
const seconds = (n) => { for (let i = 0; i < n; i++) for (const run of [...ticks]) run(); };
const alive = () => workers.filter((w) => w.alive).length;
const arrive = async (answer = new Response("code")) => { requests.at(-1).resolve(answer); await settle(); return workers.at(-1); };
/** Load from the start; the outcome is "ready" or the message of the error. */
function load(status) {
  const one = { outcome: null };
  prepare(status).then(() => { one.outcome = "ready"; }, (error) => { one.outcome = error.message; });
  return one;
}
const check = (name, run) => test(name, async () => {
  stop(); await settle();
  workers = []; requests = [];
  await run();
  stop(); await settle();
  assert.equal(ticks.size, 0, "a clock is still running");
  assert.equal(alive(), 0, "a worker is still running");
});

check("a normal start, then a job, in one worker", async () => {
  const one = load();
  const worker = await arrive();
  assert.deepEqual(worker.got, [{ base: "http://localhost/" }]);
  worker.say({ ready: true }); await settle();
  assert.equal(one.outcome, "ready");
  seconds(SILENCE * 2); // the limit is for loading only
  const job = runAudit({ name: "job" }); await settle();
  assert.deepEqual(worker.got[1], { job: { name: "job" } });
  worker.say({ answer: 1, requests: 0 });
  assert.equal((await job).answer, 1);
  assert.equal(workers.length, 1);
});

check("silence from the start ends at the limit, and a retry works", async () => {
  const one = load();
  seconds(SILENCE - 1); await settle();
  assert.equal(one.outcome, null);
  seconds(1); await settle();
  assert.match(one.outcome, /nothing arrived for 60 seconds.*try again/);
  assert.ok(requests[0].signal.aborted);
  const two = load();
  (await arrive()).say({ ready: true }); await settle();
  assert.equal(two.outcome, "ready");
});

check("a slow download is not cut off while pieces arrive", async () => {
  const one = load();
  const worker = await arrive();
  for (let i = 1; i <= 20; i++) { seconds(SILENCE - 1); worker.say({ bytes: i * 1000 }); }
  await settle();
  assert.equal(one.outcome, null);
  seconds(SILENCE); await settle();
  assert.match(one.outcome, /nothing arrived/);
  assert.ok(!worker.alive);
});

check("progress reaches someone who asks later, in whole megabytes", async () => {
  const early = load(), heard = [];
  const worker = await arrive();
  worker.say({ status: "Loading Python for the browser (about 13 MB the first time)" });
  const late = load((text) => heard.push(text));
  for (const bytes of [500000, 2000000, 2500000, 3000000]) worker.say({ bytes });
  worker.say({ status: "Loading the audit program" });
  worker.say({ bytes: 4000000 });
  assert.deepEqual(heard, ["Loading Python for the browser (about 13 MB the first time)",
    "Loading Python for the browser (about 13 MB the first time, 2 MB so far)",
    "Loading Python for the browser (about 13 MB the first time, 3 MB so far)", "Loading the audit program"]);
  worker.say({ ready: true }); await settle();
  assert.deepEqual([early.outcome, late.outcome, workers.length], ["ready", "ready", 1]);
});

check("Stop while worker.js loads: no worker starts when it arrives after all", async () => {
  const one = load();
  stop(); await settle();
  assert.equal(one.outcome, "stopped");
  await arrive();
  assert.equal(workers.length, 0);
});

check("Stop, then a retry while the old worker.js still arrives", async () => {
  load(); stop();
  const two = load();
  requests[0].resolve(new Response("old")); await settle();
  assert.equal(workers.length, 0);
  (await arrive()).say({ ready: true }); await settle();
  assert.deepEqual([two.outcome, workers.length], ["ready", 1]);
});

check("Stop while Python loads, and late messages of that worker", async () => {
  const one = load(), old = await arrive();
  stop(); await settle();
  assert.equal(one.outcome, "stopped");
  const two = load(), heard = [];
  prepare((text) => heard.push(text));
  for (const late of [{ ready: true }, { failed: "late" }, { status: "late" }]) old.say(late);
  await settle();
  assert.deepEqual([two.outcome, heard, old.alive], [null, [], false]);
});

check("Stop during a job ends it, and the next one gets a new worker", async () => {
  load(); (await arrive()).say({ ready: true }); await settle();
  const job = runAudit({}).catch((error) => error.message); await settle();
  stop();
  assert.equal(await job, "stopped");
  load(); await arrive();
  assert.deepEqual([workers.length, alive()], [2, 1]);
});

check("failed tries leave no worker behind and name the file", async () => {
  for (let i = 0; i < 3; i++) {
    const one = load();
    (await arrive()).say({ failed: "could not load python/python_stdlib.zip (404)" }); await settle();
    assert.match(one.outcome, /^Python could not be loaded: could not load python\/python_stdlib\.zip \(404\)\. Check/);
    assert.equal(alive(), 0);
  }
});

check("worker.js missing, or no connection", async () => {
  const one = load(); await arrive(new Response("not found", { status: 404 }));
  assert.match(one.outcome, /could not load worker\.js \(404\)/);
  const two = load(); requests.at(-1).reject(new TypeError("Failed to fetch")); await settle();
  assert.match(two.outcome, /could not load worker\.js\. Check/);
  assert.equal(workers.length, 0);
});

check("a job that fails keeps Python loaded", async () => {
  load(); const worker = await arrive(); worker.say({ ready: true }); await settle();
  const job = runAudit({}).catch((error) => error.message); await settle();
  worker.say({ failed: "the file changed" });
  assert.equal(await job, "the file changed");
  assert.ok(worker.alive);
});
