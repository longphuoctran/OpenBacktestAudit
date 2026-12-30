// Starts Python (Pyodide) with the project's own files and runs one audit at a time.
// Used by worker.js in the browser and by check_node.mjs without one, so both test the same code.

const PROGRAMS = ["audit.py", "bootstrap.py", "provenance.py", "adapter.py"];
const FOLDER = "/app";

/** base: address of the built site. read(path): the bytes of one of its files. */
export async function start({ base, read, say }) {
  say("Loading Python for the browser (about 13 MB the first time)");
  const { loadPyodide } = await import(`${base}python/pyodide.mjs`);
  const python = await loadPyodide({ indexURL: pythonFolder(base) });
  say("Loading the audit program");
  python.FS.mkdirTree(FOLDER);
  for (const name of PROGRAMS) python.FS.writeFile(`${FOLDER}/${name}`, await read(`app/${name}`));
  python.FS.writeFile(`${FOLDER}/tzdata.zip`, await read("python/tzdata.zip")); // time zones
  python.runPython(`
import os, sys
sys.path[:0] = ["${FOLDER}"]
sys.path.append("${FOLDER}/tzdata.zip")
os.chdir("${FOLDER}")
import json, adapter
from pathlib import Path

def page_audit(request):
    request = json.loads(request)
    features = "features.csv" if request["features"] else None
    view = adapter.run("trades.csv", features, **request["options"])
    text = None if view["error"] else adapter.report(
        view, request["names"], request["version"], request["made_at"])
    return json.dumps({"view": view, "report": text, "commands": adapter.shown_command(view, request["names"]),
                       "limits": {"future": adapter.FUTURE_LIMIT, "fills": adapter.FILL_LIMIT}},
                      allow_nan=False)
`);
  const run = python.globals.get("page_audit");
  const place = (name, bytes) => {
    const path = `${FOLDER}/${name}`;
    if (python.FS.analyzePath(path).exists) python.FS.unlink(path);
    if (bytes) python.FS.writeFile(path, bytes);
  };
  return function audit({ trades, features, options, names, version, made_at }) {
    place("trades.csv", trades);
    place("features.csv", features);
    try {
      return JSON.parse(run(JSON.stringify({ features: Boolean(features), options, names, version, made_at })));
    } finally {
      place("trades.csv", null);
      place("features.csv", null);
    }
  };
}

function pythonFolder(base) {
  // In Node, Pyodide wants a path instead of a file: address.
  return base.startsWith("file:") ? decodeURIComponent(new URL(`${base}python/`).pathname) : `${base}python/`;
}
