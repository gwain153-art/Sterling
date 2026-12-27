// The wall's three windows over everything else: approvals, chats and the work journal.
import {esc} from "/s/shared/link.js";
import {chatLog, sendOnEnter} from "/s/shared/chatlog.js";
import {when} from "/s/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const SHEETS = {approvals: "apprSheet", chats: "chatSheet", journal: "jSheet"};

/** send(msg): to the core. onChange(open): a window opened or closed. */
export function makeSheets({send, onChange = () => {}}) {
  let open = null;
  function show(which) {
    if (open === which) return;
    open = which;
    for (const [name, id] of Object.entries(SHEETS)) $(id).hidden = name !== which;
    // What's behind can't be reached with the keyboard while a window is open.
    for (const el of document.querySelectorAll("#calm,#dash,#near,#cards,#spots,#keys,#lines")) el.inert = !!which;
    if (!which) document.activeElement?.blur();
    onChange(which);
  }

  // ---------- approvals: the same requests as the phone's Inbox ----------
  let approvals = [];
  function renderApprovals() {
    $("apprList").innerHTML = approvals.length ? approvals.map((a) => `<div class="aitem"><b>${esc(a.title)}</b>${a.detail ? `<p>${esc(a.detail)}</p>` : ""}`
      + `<div class="aacts"><button class="btn go" data-a="${a.id}" data-ok="1">Approve</button><button class="btn" data-a="${a.id}" data-ok="0">Reject</button></div></div>`).join("")
      : `<div class="none">Nothing waiting</div>`;
  }
  $("apprClose").addEventListener("click", () => show(null));
  $("apprSheet").addEventListener("click", (e) => {
    if (e.target === $("apprSheet")) return show(null);
    const b = e.target.closest("button[data-a]");
    if (!b) return;
    b.closest(".aacts").querySelectorAll("button").forEach((x) => { x.disabled = true; });
    send({t: "approve", id: Number(b.dataset.a), ok: b.dataset.ok === "1"});
    if (approvals.length <= 1) setTimeout(() => open === "approvals" && show(null), 400);   // that was the last one
  });

  // ---------- chats: the same as the phone's Chats tab ----------
  // Each keeps its own conversation and all share Sterling's memory. Typing on the wall and "Hey Sterling" stay in the
  // first one. Private phone chats never come here.
  let list = [], shown = 0, editing = null, deleting = null;
  const log = chatLog($("cLog"), {cls: (role) => `cmsg ${role === "user" ? "me" : "st"}`, links: false, showChips: false, onBusy: (on) => $("cForm").classList.toggle("busy", on)});
  function renderChats() {
    $("cHead").textContent = (list.find((c) => c.id === shown) || {}).title || "Hey Sterling";
    $("cList").innerHTML = list.map((c) => {
      const head = `<button class="copen" data-c="open"><b>${esc(c.title)}</b><small>${esc(c.when ? when(c.when) : "No messages yet")}${c.default ? ", by voice" : ""}</small></button>`;
      if (editing === c.id) return `<div class="citem" data-id="${c.id}"><input aria-label="Chat name" value="${esc(c.title)}" maxlength="80">`
        + `<div class="cacts"><button data-c="cancel">Cancel</button><button class="yes" data-c="save">Save</button></div></div>`;
      if (deleting === c.id) return `<div class="citem" data-id="${c.id}">${head}<p>Delete this chat? What Sterling learned stays in memory.</p>`
        + `<div class="cacts"><button data-c="cancel">Cancel</button><button class="yes" data-c="really">Delete</button></div></div>`;
      return `<div class="citem${c.id === shown ? " cur" : ""}" data-id="${c.id}">${head}`
        + (c.default ? "" : `<div class="cacts"><button data-c="rename">Rename</button><button data-c="delete">Delete</button></div>`) + "</div>";
    }).join("");
    $("cList").querySelector("input")?.focus();
  }
  const undo = () => { const was = editing !== null || deleting !== null; editing = deleting = null; if (was) renderChats(); return was; };
  sendOnEnter($("cIn"), $("cForm"));
  $("cClose").addEventListener("click", () => show(null));
  $("cNew").addEventListener("click", () => send({t: "chat", op: "new"}));
  $("cStop").addEventListener("click", () => { send({t: "stop", chat: shown}); $("cIn").focus(); });
  $("cForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("cIn").value.trim();
    if (text) send({t: "say", text, chat: shown, typed: true});
    $("cIn").value = "";
  });
  $("cList").addEventListener("click", (e) => {
    const b = e.target.closest("[data-c]"), it = b && b.closest(".citem");
    if (!it) return;
    const id = Number(it.dataset.id), act = b.dataset.c;
    if (act === "open") { send({t: "chat", op: "open", id}); $("cIn").focus(); }
    else if (act === "rename") { editing = id; deleting = null; renderChats(); }
    else if (act === "delete") { deleting = id; editing = null; renderChats(); }   // asks first
    else if (act === "really") { send({t: "chat", op: "delete", id}); deleting = null; }
    else if (act === "save") {
      const title = it.querySelector("input").value.trim();
      if (title) send({t: "chat", op: "rename", id, title});
      editing = null; renderChats();
    } else undo();
  });
  $("cList").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) e.target.closest(".citem").querySelector('[data-c="save"]').click(); });

  // ---------- the work journal ----------
  // George talks to the Jabra (or types), Sterling writes it down, and "End and save" tidies it into notes with a short
  // title. "Start my work journal" and "end journal" work by voice too; the window opens by itself when an entry starts.
  let journal = {on: false, lines: []}, jMode = "", jShown = null, jDrawn = "";
  const JBAR = {
    off: `<button class="btn go" data-j="start">Start an entry</button>`,
    busy: "",
    on: `<textarea id="jText" rows="1" aria-label="Journal text" placeholder="Talk to the Jabra, or type here" spellcheck="false"></textarea>`
      + `<button class="btn" data-j="discard">Throw away</button><button class="btn" data-j="add">Add</button><button class="btn go" data-j="end">End and save</button>`,
  };
  const listJournal = () => send({t: "journal", op: "list", q: $("jQ").value.trim(), day: $("jDay").value});
  function renderJournal() {
    const m = journal.busy ? "busy" : journal.on ? "on" : "off";
    $("journB").classList.toggle("rec", !!journal.on);
    $("journB").textContent = journal.on ? "Journal, recording" : "Journal";
    if (m !== jMode) {
      if (m === "on" && jMode !== "" && open !== "journal") openIt("journal");   // just started, e.g. by voice
      jMode = m; $("jBar").innerHTML = JBAR[m];
      if (m !== "off") jShown = null;
    }
    const key = `${m}|${jShown ? `${jShown.id}|${jShown.title}|${jShown.notes}` : ""}|${(journal.lines || []).length}|${journal.jabra}`;
    if (key === jDrawn) return;   // nothing new: keep his place in a long entry
    jDrawn = key;
    if (m === "busy") { $("jHead").textContent = "Writing up your notes"; $("jPane").innerHTML = ""; return; }
    if (m === "on") {
      $("jHead").textContent = `Recording since ${journal.since}`;
      $("jPane").innerHTML = `<div class="jhint">${journal.jabra ? "The Jabra is listening: just talk. Say \"end journal\" when you're done." : "Type below, then Add. Press End and save when you're done."}</div>`
        + journal.lines.map((l) => `<p class="jline">${esc(l)}</p>`).join("");
      $("jPane").scrollTop = $("jPane").scrollHeight;
      return;
    }
    if (jShown) {
      $("jHead").textContent = jShown.title;
      $("jPane").innerHTML = `<div class="jwhen">${esc(jShown.when)}</div><div class="jnotes">${esc(jShown.notes)}</div>`
        + `<div class="jtrans"><h3>What you said</h3><p>${esc(jShown.transcript)}</p></div>`;
      $("jPane").scrollTop = 0;
      return;
    }
    $("jHead").textContent = "Journal";
    $("jPane").innerHTML = `<div class="none">Say "start my work journal", or press Start. Pick a past entry to read it.</div>`;
  }
  $("jClose").addEventListener("click", () => show(null));
  $("jFind").addEventListener("submit", (e) => { e.preventDefault(); listJournal(); });
  $("jDay").addEventListener("change", listJournal);
  $("jList").addEventListener("click", (e) => { const b = e.target.closest("[data-je]"); if (b) send({t: "journal", op: "open", id: Number(b.dataset.je)}); });
  $("jBar").addEventListener("click", (e) => {
    const b = e.target.closest("[data-j]");
    if (!b) return;
    const act = b.dataset.j, text = $("jText")?.value.trim();
    if (act === "discard" && !b.dataset.sure) { b.dataset.sure = "1"; b.textContent = "Sure? Throw away"; return; }   // asks first
    if ((act === "add" || act === "end") && text) { send({t: "journal", op: "add", text}); $("jText").value = ""; }
    if (act !== "add") send({t: "journal", op: act});
  });

  function openIt(which) {
    undo();
    if (which === "approvals") renderApprovals();
    show(which);
    if (which === "chats") { send({t: "chat", op: "open", id: shown}); renderChats(); $("cIn").focus(); }
    if (which === "journal") {
      listJournal(); renderJournal();
      if (jShown) send({t: "journal", op: "open", id: jShown.id});   // it may have been changed since
    }
  }
  return {
    get open() { return open; },
    get recording() { return !!journal.on; },
    get writing() { return $("cForm").classList.contains("busy"); },
    log,
    /** Is this message for the chat that's on the screen? */
    mine: (m) => (m.chat || 0) === shown,
    show: openIt,
    close: () => show(null),
    /** The latest from the core. */
    state(s) {
      approvals = s.approvals;
      renderApprovals();
      journal = s.journal || journal;
      renderJournal();
      if (s.private && open) show(null);   // someone's here: none of this is for the wall now
    },
    chats(m) {
      list = m.chats || [];
      if (!list.some((c) => c.id === shown)) { shown = 0; if (open === "chats") send({t: "chat", op: "open", id: 0}); }   // deleted
      renderChats();
    },
    history(m) {   // the chat just opened
      shown = m.chat || 0;
      log.clear(m.messages.length ? "" : `<div class="none" data-empty>${shown ? "New chat. Sterling still knows you." : "Nothing yet"}</div>`);
      m.messages.forEach((x) => log.add(x.role, x.text));
      log.end();
      renderChats();
    },
    entries(m) {
      $("jList").innerHTML = m.entries.length ? m.entries.map((e) => `<div class="citem${jShown && jShown.id === e.id ? " cur" : ""}"><button class="copen" data-je="${e.id}"><b>${esc(e.title)}</b><small>${esc(e.when)}</small></button></div>`).join("")
        : `<div class="none">${m.q || m.day ? "No entries match that" : "No entries yet"}</div>`;
    },
    entry(m) { jShown = m.entry; renderJournal(); listJournal(); },
    saved(m) { if (open === "journal") send({t: "journal", op: "open", id: m.id}); },   // show the notes it just wrote or changed
    /** A key pressed while a window is open: typing goes there, not to the quick box. True if it was used here. */
    key(e) {
      if (!open) return false;
      const away = e.key === "Escape", letter = e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey;
      if (open === "chats") {
        if (away) { if (!undo()) show(null); }
        else if (!e.target.matches?.("input,textarea") && letter) $("cIn").focus();
      } else if (away) show(null);
      else if (open === "journal" && e.key === "Enter" && !e.shiftKey && e.target.id === "jText") { e.preventDefault(); $("jBar").querySelector('[data-j="add"]').click(); }
      return true;
    },
  };
}
