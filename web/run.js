// Talks to worker.js. Shared by the page and by selfcheck.html.

export const SILENCE = 60; // give up loading after this many seconds without any sign of progress

const LOADING = "Loading Python for the browser (about 13 MB the first time"; // engine.js says this, and ")"

let current = null; // the one worker, while it loads and after that
let onStatus = () => {};

const base = new URL("./", location.href).href.replace(/[?#].*$/, "");

/** Start a worker and load Python in it. Whatever goes wrong, end() leaves nothing of it running. */
function begin() {
  const mine = { worker: null, status: "", finish: null, ready: null, loaded: false };
  const download = new AbortController();
  let quiet = 0;
  // Counts seconds that really passed here, so a phone waking up from sleep does not fail at once.
  const clock = setInterval(() => {
    quiet += 1;
    if (quiet >= SILENCE) mine.end(unloaded(`nothing arrived for ${SILENCE} seconds`));
  }, 1000);

  mine.end = (error) => {
    if (current === mine) current = null;
    clearInterval(clock);
    download.abort();
    mine.worker?.terminate();
    mine.finish.reject(error);
  };

  const progress = (bytes) => { // whole megabytes, because screen readers read out every change
    const now = `${LOADING}, ${Math.floor(bytes / 1e6)} MB so far)`;
    if (bytes >= 1e6 && mine.status.startsWith(LOADING) && mine.status !== now) onStatus(mine.status = now);
  };

  const listen = ({ data }) => {
    if (current !== mine) return; // sent before the worker was ended
    quiet = 0;
    if (data.status) onStatus(mine.status = data.status);
    else if (data.bytes) progress(data.bytes);
    else if (data.failed !== undefined) {
      if (!mine.loaded) mine.end(unloaded(data.failed));
      else mine.finish.reject(new Error(data.failed));
    } else if (data.ready) {
      mine.loaded = true;
      clearInterval(clock);
      mine.finish.resolve();
    } else if (data.answer) mine.finish.resolve(data);
  };

  const launch = async () => {
    const answer = await fetch(`${base}worker.js`, { signal: download.signal }).catch(() => null);
    const code = answer?.ok && await answer.blob().catch(() => null);
    if (current !== mine) return; // stopped or given up meanwhile
    if (!code) throw unloaded(`could not load worker.js${answer && !answer.ok ? ` (${answer.status})` : ""}`);
    const address = URL.createObjectURL(new Blob([code], { type: "text/javascript" }));
    mine.worker = new Worker(address, { type: "module" });
    mine.worker.onmessage = listen;
    mine.worker.onerror = (event) => mine.end(new Error(event.message || "Python could not start in this browser"));
    mine.worker.postMessage({ base });
  };

  current = mine;
  mine.ready = new Promise((resolve, reject) => { mine.finish = { resolve, reject }; });
  launch().catch(mine.end);
  return mine;
}

const unloaded = (why) => new Error(`Python could not be loaded: ${why}. Check your connection and try again.`);

/** Load Python once, before any file is chosen. */
export function prepare(status = () => {}) {
  onStatus = status;
  if (current && !current.loaded && current.status) status(current.status); // loading began before anyone listened
  return (current ?? begin()).ready;
}

/** job: trades and features as File or Blob, options for adapter.run, names, version, made_at. */
export async function runAudit(job, status) {
  await prepare(status);
  status?.("Checking the trades");
  return new Promise((resolve, reject) => {
    current.finish = { resolve, reject };
    current.worker.postMessage({ job });
  });
}

export function stop() {
  current?.end(new Error("stopped"));
}
