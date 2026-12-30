// Talks to worker.js. Shared by the page and by selfcheck.html.

let worker = null;
let starting = null;
let finish = null;
let onStatus = () => {};

const base = new URL("./", location.href).href.replace(/[?#].*$/, "");

function ask(message) {
  return new Promise((resolve, reject) => {
    finish = { resolve, reject };
    worker.postMessage(message);
  });
}

async function boot() {
  const code = await (await fetch(`${base}worker.js`)).blob();
  worker = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })), { type: "module" });
  worker.onmessage = ({ data }) => {
    if (data.status) onStatus(data.status);
    else if (data.failed !== undefined) finish.reject(new Error(data.failed));
    else finish.resolve(data);
  };
  worker.onerror = (event) => finish.reject(new Error(event.message || "Python could not start in this browser"));
  await ask({ base });
}

/** Load Python once, before any file is chosen. */
export function prepare(status = () => {}) {
  onStatus = status;
  starting ??= boot().catch((error) => {
    starting = null;
    throw error;
  });
  return starting;
}

/** job: trades and features as File or Blob, options for adapter.run, names, version, made_at. */
export async function runAudit(job, status) {
  await prepare(status);
  status?.("Checking the trades");
  return ask({ job });
}

export function stop() {
  worker?.terminate();
  finish?.reject(new Error("stopped"));
  worker = starting = finish = null;
}
