// Tests the built site in Chromium: first load on good, slow, broken and silent connections, Stop,
// retry, the example and the self-check. Needs Node 20 or later and Playwright, which this project
// does not install for you: npm install --no-save playwright && npx playwright install chromium
//
//     python3 web/build.py && node web/check_browser.cjs
//     node web/check_browser.cjs --wait      also waits for the real 60 second time limit
//     node web/check_browser.cjs 1/4         one of four parts, to run them side by side
//
// A server on this computer plays the bad connections. Synthetic files only.
const http = require("node:http"), fs = require("node:fs"), path = require("node:path");
const { chromium } = require("playwright");

const SITE = path.resolve(__dirname, "../_site");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".wasm": "application/wasm" };
const WASM = "python/pyodide.asm.wasm", TRADES = "examples/try_page_trades.csv";
const WAIT = 30000;
let rules = {}, seen = [];

// A rule is { kind, times }. times: how many requests it applies to, or every one.
const server = http.createServer((request, answer) => {
  const name = decodeURIComponent(request.url.split("?")[0]).slice(1) || "index.html";
  const file = path.join(SITE, name), rule = rules[name], type = TYPES[path.extname(name)] ?? "application/octet-stream";
  const kind = rule && (rule.times === undefined || rule.times-- > 0) ? rule.kind : "";
  seen.push({ method: request.method, body: Number(request.headers["content-length"] || 0) });
  if (!file.startsWith(SITE + path.sep) || !fs.existsSync(file) || kind === "missing") return answer.writeHead(404).end("not found");
  if (kind === "no answer") { rule.late = () => answer.writeHead(200, { "content-type": type }).end(fs.readFileSync(file)); return; }
  const data = fs.readFileSync(file), third = data.subarray(0, Math.floor(data.length / 3));
  answer.writeHead(200, { "content-type": kind === "wrong type" ? "text/plain" : type,
    "content-length": data.length, "cache-control": "no-store" });
  if (kind === "interrupted") answer.write(third, () => setTimeout(() => answer.destroy(), 50));
  else if (kind === "silent") answer.write(third);
  else if (kind === "slow") { // about 2 MB a second
    let at = 0;
    const clock = setInterval(() => { answer.write(data.subarray(at, at += 200000)); if (at >= data.length) { clearInterval(clock); answer.end(); } }, 100);
    answer.on("close", () => clearInterval(clock));
  } else answer.end(data);
});

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const state = (page) => page.evaluate(() => {
  const $ = (id) => document.getElementById(id);
  return { status: $("status").hidden ? "" : $("status").textContent, stop: !$("stop").hidden,
    ready: !$("example").disabled, answer: $("answer").hidden ? "" : $("answer-title").textContent };
});
async function until(page, test, ms = WAIT) {
  for (const start = Date.now(); ;) {
    const now = await state(page);
    if (test(now)) return now;
    if (Date.now() - start > ms) throw new Error(`waited ${ms / 1000} s: ${JSON.stringify(now)}`);
    await sleep(50);
  }
}
function must(condition, what) { if (!condition) throw new Error(what); }
const settled = (now) => now.ready && (now.answer || now.status);
async function press(page) { // clear the last message first, or a retry is judged by it
  await page.evaluate(() => { for (const id of ["status", "answer"]) document.getElementById(id).hidden = true; });
  await page.click("#example");
}
async function works(page) {
  rules = {};
  await press(page);
  const now = await until(page, settled);
  must(/202\.00.*537\.80/.test(now.answer), `no example result: ${JSON.stringify(now)}`);
  must(page.workers().length === 1, `${page.workers().length} workers are running`);
}
async function fails(page, text) {
  const now = await until(page, settled);
  must(!now.answer && !now.stop && text.test(now.status), `wrong message: ${JSON.stringify(now)}`);
}

const tests = [];
const test = (name, broken, run, options = {}) => tests.push({ name, broken, run, ...options });

test("normal start", {}, works);
test("slow load shows how far it is", { [WASM]: { kind: "slow" } }, async (page) => {
  await press(page);
  await until(page, (now) => now.stop && /[2-9] MB so far/.test(now.status));
  must(/202\.00/.test((await until(page, settled)).answer), "no result");
});
for (const file of [WASM, "python/pyodide.asm.mjs", "python/pyodide.mjs", "python/python_stdlib.zip", "python/tzdata.zip", "app/audit.py", "engine.js", "worker.js", TRADES]) {
  for (const kind of ["missing", "interrupted"]) {
    test(`${file} ${kind}, then a retry`, { [file]: { kind } }, async (page) => {
      await press(page);
      await fails(page, /could not load|interrupted|dynamically imported/);
      await works(page);
    });
  }
}
test("one dropped download before the button is pressed", { [WASM]: { kind: "interrupted", times: 1 } }, async (page) => { await sleep(2000); await works(page); });
test("wrong file type, then a retry", { [WASM]: { kind: "wrong type" } }, async (page) => { await press(page); await fails(page, /could not start/); await works(page); });
test("three failures, then a retry, leave one worker", { [WASM]: { kind: "missing" } }, async (page) => {
  for (let i = 0; i < 3; i++) { await press(page); await fails(page, /pyodide\.asm\.wasm \(404\)/); }
  await sleep(200);
  must(page.workers().length === 0, `${page.workers().length} workers are left`);
  await works(page);
});
for (const [file, kind] of [[WASM, "silent"], [WASM, "no answer"], ["python/pyodide.asm.mjs", "silent"], ["worker.js", "no answer"], [TRADES, "silent"]]) {
  test(`${file} ${kind}: the time limit, then a retry`, { [file]: { kind } }, async (page) => {
    await press(page);
    await sleep(1500);
    await page.clock.runFor(50000);
    must((await state(page)).stop, "gave up too early");
    await page.clock.runFor(15000);
    await fails(page, /60 seconds/);
    await works(page);
  }, { clock: true });
}
test("the real time limit", { [WASM]: { kind: "silent" } }, async (page) => {
  const start = Date.now();
  await press(page);
  await until(page, settled, 75000);
  await fails(page, /60 seconds/);
  must(Date.now() - start > 50000, "gave up too early");
  await works(page);
}, { slow: true });
for (const [file, kind] of [[WASM, "silent"], [WASM, "slow"], ["engine.js", "no answer"], ["worker.js", "no answer"], [TRADES, "no answer"]]) {
  test(`Stop while ${file} is ${kind}, a late arrival, then a retry`, { [file]: { kind, times: 1 } }, async (page) => {
    const rule = rules[file];
    await press(page);
    await sleep(700);
    await page.click("#stop");
    await until(page, (now) => now.ready && !now.stop && now.status === "Stopped.", 2000);
    rule.late?.();
    await sleep(3000);
    const now = await state(page);
    must(now.status === "Stopped." && !now.answer && now.ready, `started again by itself: ${JSON.stringify(now)}`);
    await works(page);
  });
}
test("own files: nothing is sent, and it works offline afterwards", {}, async (page) => {
  await page.setInputFiles("#trades", path.join(SITE, TRADES));
  await page.click("#own button[type=submit]");
  must((await until(page, settled)).answer, "no result");
  const before = seen.length;
  await page.context().setOffline(true);
  await page.evaluate(() => { document.getElementById("answer").hidden = true; });
  await page.click("#own button[type=submit]");
  must((await until(page, settled)).answer, "no result offline");
  must(seen.length === before, "a request was made");
  must(seen.every((one) => one.method === "GET" && !one.body), "something was sent");
});
test("the self-check", {}, async (page) => {
  await page.goto(`${page.url()}selfcheck.html`);
  await page.click("#go");
  await page.waitForFunction(() => !document.getElementById("go").disabled, null, { timeout: 60000 });
  const text = await page.textContent("#status");
  must(/^All 12 files agree.* recorded 0 network requests/.test(text), text);
});

(async () => {
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const browser = await chromium.launch();
  const [part, parts] = (process.argv.find((word) => /^\d+\/\d+$/.test(word)) ?? "1/1").split("/").map(Number);
  const chosen = tests.filter((one) => !one.slow || process.argv.includes("--wait")).filter((_, i) => i % parts === part - 1);
  let failed = 0;
  console.log(`Chromium ${browser.version()}`);
  for (const one of chosen) {
    [rules, seen] = [one.broken, []];
    const context = await browser.newContext(), page = await context.newPage();
    let problem = "";
    page.on("pageerror", (error) => { problem ||= `error on the page: ${error.message}`; });
    try {
      if (one.clock) await page.clock.install();
      await page.goto(`http://127.0.0.1:${server.address().port}/`);
      await one.run(page);
    } catch (error) { problem ||= error.message.split("\n")[0]; }
    failed += Boolean(problem);
    console.log(problem ? `FAIL  ${one.name}\n      ${problem}` : `pass  ${one.name}`);
    await context.close();
  }
  await browser.close();
  server.closeAllConnections();
  server.close();
  console.log(`${chosen.length - failed} of ${chosen.length} passed.`);
  process.exitCode = failed ? 1 : 0;
})();
