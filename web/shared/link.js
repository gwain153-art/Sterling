// WebSocket link to Sterling core, with automatic reconnect.
// Usage: const link = connect("phone", {onStatus, onAuthFail}); link.on("state", fn); link.send({...})

const TOKEN_KEY = "sterling.pin";

export function savedPin() {
  try { return localStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; }
}
export function savePin(pin) {
  try { localStorage.setItem(TOKEN_KEY, pin); } catch { /* private browsing */ }
}

export function connect(device, {onStatus = () => {}, onAuthFail = () => {}} = {}) {
  const handlers = new Map();
  const queue = [];
  let ws = null, wait = 500, gen = 0, authed = false, stopped = false;

  function open() {
    const mine = ++gen;
    authed = false;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws?device=${device}&token=${encodeURIComponent(savedPin())}`);
    onStatus("connecting");
    ws.onmessage = (e) => {
      if (mine !== gen) return;
      let msg;
      try { msg = JSON.parse(e.data); } catch { return; }
      if (msg.t === "auth") {
        if (!msg.ok) { stopped = true; onAuthFail(); return; }
        authed = true;
        wait = 500;
        onStatus("online");
        while (queue.length) ws.send(JSON.stringify(queue.shift()));
        return;
      }
      (handlers.get(msg.t) || []).forEach((fn) => fn(msg));
    };
    ws.onclose = () => {
      if (mine !== gen || stopped) return;
      onStatus("offline");
      setTimeout(() => { if (mine === gen && !stopped) open(); }, wait);
      wait = Math.min(wait * 2, 8000);
    };
  }
  open();

  return {
    on(type, fn) { handlers.set(type, [...(handlers.get(type) || []), fn]); return this; },
    send(msg) {
      if (ws && ws.readyState === 1 && authed) ws.send(JSON.stringify(msg));
      else queue.push(msg);
    },
    retry() {
      stopped = false;
      const old = ws;
      open();
      try { old.close(); } catch { /* already closed */ }
    },
  };
}

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);

// Reload for a new version only once the page itself loads, so a reload that lands while Sterling
// restarts doesn't leave the screen on the browser's "can't connect" page (which never retries).
export async function reloadWhenUp(tries = 30) {
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(location.pathname, {cache: "no-store"});
      if (r.ok) { location.reload(); return; }
    } catch { /* still restarting */ }
    await new Promise((res) => setTimeout(res, 2000));
  }
  location.reload();
}
