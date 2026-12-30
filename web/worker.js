// Runs the audit in its own thread, so the page stays usable. try.js starts this file from a
// blob, because then the page's Content-Security-Policy applies here as well.

let audit;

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
      const { start } = await import(`${data.base}engine.js`);
      const read = async (path) => {
        const answer = await fetch(data.base + path, { credentials: "omit" });
        if (!answer.ok) throw new Error(`could not load ${path} (${answer.status})`);
        return new Uint8Array(await answer.arrayBuffer());
      };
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
