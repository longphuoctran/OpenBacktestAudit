import { compareCase } from "./compare.js";
import { prepare, runAudit } from "./run.js";

const $ = (id) => document.getElementById(id);
const get = async (path) => {
  const answer = await fetch(path);
  if (!answer.ok) throw new Error(`could not load ${path}`);
  return answer;
};

function status(text) {
  $("status").textContent = text;
  $("status").hidden = false;
}

$("go").onclick = async () => {
  $("go").disabled = true;
  $("results").hidden = false;
  $("results").tBodies[0].replaceChildren();
  try {
    const { python, cases } = await (await get("expected.json")).json();
    // Everything is fetched first, so that requests during the audits can be counted.
    for (const one of cases) {
      one.files = await Promise.all([one.ledger, one.features].map(async (path) => path && (await get(path)).blob()));
    }
    await prepare(status);
    const seen = () => performance.getEntriesByType("resource").length;
    const before = seen();
    let failed = 0, identical = 0, requests = 0;
    for (const one of cases) {
      const [trades, features] = one.files;
      const done = await runAudit({ trades, features, version: "", made_at: "", options: one.options,
        names: { "trades.csv": "trades.csv", "features.csv": "features.csv" } }, status);
      requests += done.requests;
      const result = compareCase(one, done.answer.view);
      const good = !result.differences.length;
      failed += !good;
      identical += good && result.identical;
      const row = document.createElement("tr");
      for (const text of [one.name, one.runs.map((r) => r.code).join(", "), result.values,
        good ? (result.identical ? "✓ Identical text" : "✓ Same values") : `✕ ${result.differences.slice(0, 3).join("; ")}`]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      $("results").tBodies[0].append(row);
    }
    requests += seen() - before;
    status(`${failed ? `${failed} of ${cases.length} files differ.` : `All ${cases.length} files agree with the command line (Python ${python}). ${identical} give exactly the same text.`} `
      + `Your browser recorded ${requests} network requests while the files were being checked.`);
  } catch (error) {
    status(`Something went wrong: ${error.message}`);
  }
  $("go").disabled = false;
};
