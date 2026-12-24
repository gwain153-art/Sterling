// One chat's messages, the same on the phone and the wall: replies appear as they're written, with the steps Sterling
// is taking above them; he can add something or stop it part-way.
import {esc} from "/s/shared/link.js";
import {md} from "/s/shared/md.js";

export function chatLog(box, {cls, links = true, showChips = true, onBusy = () => {}} = {}) {
  let live = null;   // the reply being written: {el, steps, text}
  const atEnd = () => box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  // Follow new text only if he's at the bottom: scrolling up to read stays put.
  const follow = (fn, always) => { const stick = always || atEnd(); const r = fn(); if (stick) box.scrollTop = box.scrollHeight; return r; };
  const chipsHtml = (chips) => (showChips && chips && chips.length ? `<div class="meta">${chips.map((c) => `<span class="chip${c === "Fast lane" ? " fast" : ""}">${esc(c)}</span>`).join("")}</div>` : "");
  function put(role, html, extra = "", before = null) {
    box.querySelector("[data-empty]")?.remove();
    const d = document.createElement("div");
    d.className = `${cls(role)} ${extra}`.trim();
    d.innerHTML = html;
    box.insertBefore(d, before);
    return d;
  }
  const stepsHtml = (steps, done) => (!steps.length ? "" : done
    ? `<details class="steps"><summary>${steps.length} step${steps.length === 1 ? "" : "s"}</summary>${steps.map((s) => `<div>${esc(s)}</div>`).join("")}</details>`
    : `<div class="steps">${steps.slice(-4).map((s, i, a) => `<div${i === a.length - 1 ? ' class="now"' : ""}>${esc(s)}</div>`).join("")}</div>`);
  function draw() {
    const t = live.text.trimStart();
    live.el.innerHTML = stepsHtml(live.steps, false) + (t ? md(t, {links}) : live.steps.length ? "" : `<div class="steps"><div class="now">Thinking…</div></div>`);
  }
  function start(steps = [], text = "", extra = "") {
    live = {el: put("sterling", "", `md live ${extra}`), steps: [...steps], text, extra};
    draw();
  }
  function settle(text, chips) {   // the reply (or the part before he added something) is finished
    const {el, steps} = live;
    live = null;
    if (!text && !steps.length) { el.remove(); return; }
    el.classList.remove("live");
    el.innerHTML = stepsHtml(steps, true) + md(text, {links}) + chipsHtml(chips);
  }
  return {
    clear(html) { live = null; box.innerHTML = html || ""; onBusy(false); },
    end() { box.scrollTop = box.scrollHeight; },
    add(role, text, {chips = [], extra = ""} = {}) {
      if (!text) return null;                                // "show me the music": the screen moving was the answer
      return follow(() => put(role, (role === "user" ? esc(text) : md(text, {links})) + chipsHtml(chips), `${role === "user" ? "" : "md "}${extra}`, live ? live.el : null), role === "user");
    },
    busy(on, steps, text, extra) {
      onBusy(on);
      follow(() => { if (on && !live) start(steps, text, extra); else if (!on && live) settle(live.text.trim(), []); });
    },
    step(text) { if (live) follow(() => { live.steps.push(text); draw(); }); },
    delta(text, extra) { follow(() => { if (!live) start([], "", extra); live.text += text; draw(); }); },
    split(extra) { if (live) follow(() => { settle(live.text.trim(), []); start([], "", extra); }); },
    msg(m, extra = "") {
      if (m.role === "user") {
        // Something added goes under the reply being written, which carries on until Sterling takes it in (split).
        if (m.added && live) follow(() => put("user", esc(m.text), extra), true);
        else this.add("user", m.text, {extra});
      } else if (live && !m.quick) follow(() => settle(m.tail || m.text, m.chips));
      else this.add("sterling", m.text, {chips: m.chips, extra});
    },
  };
}

/** A message box: Enter sends, Shift+Enter starts a new line. */
export function sendOnEnter(box, form) {
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
}
