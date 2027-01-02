// Runs the audit in its own thread, so the page stays usable. try.js starts this file from a
// blob, because then the page's Content-Security-Policy applies here as well.

let audit;

/**
 * Pyodide waits forever when its WebAssembly file does not load, and is vague about its other files.
 * So every download is watched here: run.js hears of each piece that arrives and of each failure.
 * After a failure run.js ends this worker, so a failed download is simply never answered.
 */
function watchDownloads(base) {
  const [load, compile] = [self.fetch, WebAssembly.instantiateStreaming];
  const fail = (text) => { postMessage({ failed: text }); return new Promise(() => {}); };
  let bytes = 0;
  self.fetch = async (address, options) => {
    const name = String(address.url ?? address).replace(base, "");
    const answer = await load(address, options).catch(() => fail(`could not load ${name}`));
    if (!answer.ok) return fail(`could not load ${name} (${answer.status})`);
    const pieces = answer.clone().body.getReader(); // a copy, so that Pyodide gets the browser's own answer
    (async () => {
      for (let piece; !(piece = await pieces.read()).done;) {
        bytes += piece.value.length;
        postMessage({ bytes });
      }
    })().catch(() => fail(`the download of ${name} was interrupted`));
    return answer;
  };
  WebAssembly.instantiateStreaming = (...given) => compile.apply(WebAssembly, given).catch(async (error) => {
    await new Promise((done) => setTimeout(done, 200)); // if the download broke off, that message comes first
    return fail(`could not start it (${error?.message ?? error})`);
  });
}

/** Everything is loaded by now. Take away the ways to reach a network before a file comes in. */
function goOffline() {
  for (const name of ["fetch", "XMLHttpRequest", "WebSocket", "WebSocketStream", "EventSource",
    "WebTransport", "Worker", "importScripts", "BroadcastChannel", "caches", "indexedDB"]) {
    Object.defineProperty(self, name, { value: undefined, writable: false, configurable: false });
  }
}

onmessage = async ({ data }) => {
  try {
    if (data.base) {
      watchDownloads(data.base);
      const { start } = await import(`${data.base}engine.js`);
      const read = async (path) =>
        new Uint8Array(await (await fetch(data.base + path, { credentials: "omit" })).arrayBuffer());
      audit = await start({ base: data.base, read, say: (text) => postMessage({ status: text }) });
      goOffline();
      postMessage({ ready: true });
      return;
    }
    const requests = () => performance.getEntriesByType("resource").length;
    const before = requests();
    const bytes = async (file) => (file ? new Uint8Array(await file.arrayBuffer()) : null);
    const answer = audit({ ...data.job, trades: await bytes(data.job.trades), features: await bytes(data.job.features) });
    postMessage({ answer, requests: requests() - before });
  } catch (error) {
    postMessage({ failed: String(error?.message ?? error) });
  }
};
