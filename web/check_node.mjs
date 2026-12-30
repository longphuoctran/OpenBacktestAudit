// Compares the built site's Python with the command line, without a browser. Needs Node 20 or later.
//
//     python3 web/build.py && node web/check_node.mjs
//
// It runs the same engine.js, Pyodide and Python files as the page, on the files in expected.json.
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const base = `${pathToFileURL(resolve(import.meta.dirname, "../_site")).href}/`;
const { start } = await import(`${base}engine.js`);
const { compareCase } = await import(`${base}compare.js`);
const read = async (path) => new Uint8Array(await readFile(new URL(path, base)));

// Any attempt to use the network during an audit ends this program with an error.
const audit = await start({ base, read, say() {} });
let attempts = 0;
globalThis.fetch = () => { attempts += 1; throw new Error("network use"); };

const { python, cases } = JSON.parse(new TextDecoder().decode(await read("expected.json")));
let failed = 0;
for (const one of cases) {
  const { view, report } = audit({
    trades: await read(one.ledger), features: one.features && (await read(one.features)), options: one.options,
    names: { "trades.csv": "trades.csv", "features.csv": "features.csv" }, version: "check", made_at: "now",
  });
  const { values, differences, identical } = compareCase(one, view);
  if (!view.error && !report) differences.push("no report was made");
  failed += differences.length > 0;
  console.log(`${differences.length ? "DIFFERENT" : identical ? "identical" : "same     "} exit ${one.runs.map((r) => r.code)}  ${values} values  ${one.name}`);
  for (const line of differences.slice(0, 5)) console.log(`          ${line}`);
}
console.log(`${cases.length - failed} of ${cases.length} files agree with the command line (Python ${python}).`);
process.exit(failed || attempts ? 1 : 0);
