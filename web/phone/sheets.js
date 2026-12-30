// The phone's windows: the inbox (what needs his OK, reminders, ideas, upgrades and the settings), Sterling's memory, and
// the work journal. They slide up over whatever he was looking at.
import {esc} from "/s/shared/link.js";
import {md} from "/s/shared/md.js";
import {IDEAS_FAILED, jobBusy, jobLine, patch, upLine} from "/s/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const none = (text) => `<div class="none">${text}</div>`;
const press = (box, on) => box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(on(b.dataset.v))));

/** send(msg): to the core. toast(text). */
export function makeSheets({send, toast}) {
  const show = (id) => $(id).classList.add("open"), shut = (id) => $(id).classList.remove("open");
  for (const [id, x] of [["inbox", "closeInbox"], ["memory", "closeMemory"], ["journal", "closeJournal"], ["jEntry", "closeEntry"], ["jobSheet", "closeJob"]]) {
    $(x).addEventListener("click", () => shut(id));
    $(id).addEventListener("click", (e) => { if (e.target === $(id)) shut(id); });     // the space around it
  }

  // ---------- inbox ----------
  function inbox(s) {
    const asks = s.approvals, rems = s.reminders, ups = s.upgrades || [], pend = s.pending || [], miss = s.missed || [];
    $("badge").hidden = !asks.length;
    $("badge").textContent = asks.length;
    patch($("approvals"), asks.length ? asks.map((a) => `<div class="item" data-id="${a.id}"><b>${esc(a.title)}</b><span class="detail">${esc(a.detail)}</span>`
      + `<div class="acts"><button data-a="${a.id}" data-ok="0">Reject</button><button class="yes" data-a="${a.id}" data-ok="1">Approve</button></div></div>`).join("") : none("Nothing waiting"));
    patch($("reminders"), rems.length ? rems.map((x) => `<div class="item row" data-id="${x.id}"><div><b>${esc(x.text)}</b>${x.when ? `<span>${esc(x.when)}</span>` : ""}</div><button class="done" data-r="${x.id}">Done</button></div>`).join("") : none("No reminders"));
    $("upWrap").hidden = !ups.length;
    patch($("upgrades"), ups.map((u) => `<div class="item"><b>${esc(u.title)}</b><span class="st-${esc(u.status)}">${esc(upLine(u))}</span>${u.summary ? `<p class="sum">${esc(u.summary)}</p>` : ""}</div>`).join(""));
    const modes = s.modes || [];
    $("modeWrap").hidden = !modes.length;
    patch($("modes"), modes.map((m) => `<button data-id="${m.id}" data-mode="${m.id}">${esc(m.name[0].toUpperCase() + m.name.slice(1))}</button>`).join(""));
    const plans = s.plans || [];
    $("planWrap").hidden = !plans.length;
    patch($("plans"), plans.map((p) => `<div class="item row" data-id="${p.id}"><div><b>${esc(p.name)}</b><span>${esc(p.when)}</span></div><button class="done" data-plan="${p.id}">Cancel</button></div>`).join(""));
    const jobs = s.jobs || [];
    $("jobWrap").hidden = !jobs.length;
    patch($("jobs"), jobs.map((j) => `<div class="item" data-id="${esc(j.id)}"><b>${esc(j.title)}</b><span class="st-${esc(j.status)}">${esc(jobLine(j))}</span>`
      + (j.summary ? `<p class="sum">${esc(j.summary)}</p>` : "")
      + (jobBusy(j) ? `<div class="acts"><button data-job="${esc(j.id)}" data-op="stop">Stop</button></div>`
        : j.report ? `<div class="acts"><button data-job="${esc(j.id)}" data-op="open">Read the report</button></div>` : "") + "</div>").join(""));
    const told = (m) => `<div class="item"><b>${esc(m.text)}</b><span>${esc(m.when)}</span></div>`;
    $("pendWrap").hidden = !pend.length;                     // things Sterling couldn't finish yet; it offers to pick them up again
    patch($("pending"), pend.map(told).join(""));
    $("missWrap").hidden = !miss.length;                     // newest first, at most 20, kept on the box only
    patch($("missed"), miss.map(told).join(""));
    ideas(s);
    press($("night"), (v) => v === (s.night_override === true ? "on" : s.night_override === false ? "off" : "auto"));
    $("awayWrap").hidden = !s.room.devices.some((d) => d.kind === "light");
    press($("away"), (v) => (v === "on") === !!s.away_light);
    $("bedWrap").hidden = !("sleep" in (s.room.phone || {}));
    press($("bed"), (v) => (v === "on") === !!s.bed_light);
    $("ver").textContent = s.version ? `Sterling ${s.version}` : "";
  }
  // Sterling's own suggestions for upgrades. "Ask for this" turns one into a normal approval.
  function ideas(s) {
    const list = s.ideas || [], job = s.ideas_job || {}, busy = job.state === "running";
    const failed = job.state === "failed" ? `<div class="item" data-key="failed"><b>${IDEAS_FAILED}</b><span>${esc(job.error)}</span></div>` : "";
    $("ideaWrap").hidden = !s.ideas_on;
    $("moreIdeas").disabled = busy;
    $("moreIdeas").textContent = busy ? "Thinking" : "New ideas";
    patch($("ideas"), failed + (list.length ? list.map((i) => `<div class="item idea" data-id="${i.id}"><b>${esc(i.title)}</b>${i.why ? `<span>${esc(i.why)}</span>` : ""}`
      + `<details><summary>Details</summary><p class="sum">${esc(i.details)}</p></details>`
      + `<div class="acts"><button data-idea="${i.id}" data-do="dismiss">Not now</button><button class="yes" data-idea="${i.id}" data-do="propose">Ask for this</button></div></div>`).join("")
      : failed ? "" : none(busy ? "Thinking up ideas" : "No ideas right now")));
  }
  $("inbox").addEventListener("click", (e) => {
    const of = (sel) => e.target.closest(sel), a = of("[data-a]"), i = of("[data-idea]"), r = of("[data-r]"), v = of("[data-v]"), j = of("[data-job]"), p = of("[data-plan]"), m = of("[data-mode]");
    if (a) { send({t: "approve", id: Number(a.dataset.a), ok: a.dataset.ok === "1"}); toast(a.dataset.ok === "1" ? "Approved" : "Rejected"); }
    else if (j) { send({t: "job", id: j.dataset.job, op: j.dataset.op}); if (j.dataset.op === "stop") toast("Stopping it"); }
    else if (m) send({t: "set_mode", id: Number(m.dataset.mode)});
    else if (p) send({t: "plan", id: Number(p.dataset.plan)});
    else if (i) send({t: "idea", id: Number(i.dataset.idea), action: i.dataset.do});
    else if (r) send({t: "done", id: Number(r.dataset.r)});
    else if (of("#moreIdeas")) send({t: "ideas"});
    else if (of("#night button")) send({t: "night", on: v.dataset.v === "auto" ? null : v.dataset.v === "on"});
    else if (of("#away button")) send({t: "away_light", on: v.dataset.v === "on"});
    else if (of("#bed button")) send({t: "bed_light", on: v.dataset.v === "on"});
  });

  // ---------- memory: every fact and rule Sterling keeps about him, each one his to change or delete ----------
  let known = {facts: [], rules: []};
  function memory(m) {
    known = m || known;
    const item = (kind, x) => `<div class="item mem" data-kind="${kind}" data-id="${x.id}"><span class="t">${esc(x.text)}</span>${x.topic ? `<small>${esc(x.topic)}</small>` : ""}`
      + `<div class="acts"><button data-m="edit">Edit</button><button data-m="delete">Delete</button></div></div>`;
    $("rules").innerHTML = known.rules.map((r) => item("rule", r)).join("") || none('No rules yet. Say "from now on" to Sterling, or add one here.');
    $("facts").innerHTML = known.facts.map((f) => item("fact", f)).join("") || none("Nothing yet. Sterling saves things you tell it about yourself.");
  }
  $("memory").addEventListener("click", (e) => {
    const b = e.target.closest("[data-m]"), it = b && b.closest(".item.mem");
    if (!it) return;
    const kind = it.dataset.kind, id = Number(it.dataset.id), act = b.dataset.m;
    if (act === "delete") { if (confirm(`Delete this ${kind}?`)) send({t: "mem", op: "delete", kind, id}); }
    else if (act === "edit") {
      const old = (known[kind === "fact" ? "facts" : "rules"].find((x) => x.id === id) || {}).text || "";
      it.innerHTML = `<textarea aria-label="Edit ${kind}">${esc(old)}</textarea><div class="acts"><button data-m="cancel">Cancel</button><button class="yes" data-m="save">Save</button></div>`;
      it.querySelector("textarea").focus();
    } else if (act === "save") { const text = it.querySelector("textarea").value.trim(); if (text) send({t: "mem", op: "edit", kind, id, text}); }
    else memory();
  });
  for (const [form, kind] of [["addRule", "rule"], ["addFact", "fact"]]) {
    $(form).addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = e.target.querySelector("input"), text = inp.value.trim();
      if (text) { send({t: "mem", op: "add", kind, text}); inp.value = ""; }
    });
  }

  // ---------- the work journal ----------
  // George talks (or types, or dictates with the keyboard's microphone) and Sterling writes it down; "End and save" tidies
  // it into notes with a short title. "Start my work journal" and "end journal" work by voice and in chat too.
  let entry = {on: false, lines: []}, drawn = "", reading = 0;   // reading: the past entry last opened
  const NOW = {
    off: `<p class="hint">Say "start my work journal" to Sterling, or tap Start. Say "end journal" when you're done.</p><button class="btn go newchat" data-j="start">Start an entry</button>`,
    busy: none("Writing up your notes"),
    on: `<div class="item jlive"><b id="jSince"></b><div id="jLines"></div></div>`
      + `<textarea id="jText" rows="3" placeholder="Type, or tap the microphone on your keyboard to dictate" aria-label="Journal text"></textarea>`
      + `<div class="acts"><button data-j="discard">Throw away</button><button data-j="add">Add</button><button class="yes" data-j="end">End and save</button></div>`,
  };
  function journal(s) {
    entry = s.journal || entry;
    $("jRec").classList.toggle("on", !!entry.on);
    const m = entry.busy ? "busy" : entry.on ? "on" : "off";
    if (m !== drawn) { drawn = m; $("jNow").innerHTML = NOW[m]; }                      // only when it changes, so typing isn't lost
    if (m !== "on") return;
    $("jSince").textContent = `Recording since ${entry.since}${entry.jabra ? ". The Jabra is listening." : ""}`;
    $("jLines").innerHTML = entry.lines.map((l) => `<p>${esc(l)}</p>`).join("") || "<span>Nothing yet</span>";
  }
  const listJournal = () => send({t: "journal", op: "list", q: $("jQ").value.trim(), day: $("jDay").value});
  $("jFind").addEventListener("submit", (e) => { e.preventDefault(); $("jQ").blur(); listJournal(); });
  $("jDay").addEventListener("change", listJournal);
  $("journal").addEventListener("click", (e) => {
    const it = e.target.closest("[data-je]"), b = e.target.closest("[data-j]");
    if (it) return send({t: "journal", op: "open", id: Number(it.dataset.je)});
    if (!b) return;
    const act = b.dataset.j, text = $("jText")?.value.trim();
    if (act === "discard" && !confirm("Throw this entry away? Nothing will be saved.")) return;
    if ((act === "add" || act === "end") && text) { send({t: "journal", op: "add", text}); $("jText").value = ""; }
    if (act !== "add") send({t: "journal", op: act});
  });

  return {
    /** Open one: inbox, memory or journal. at: the part of it to start from, or the top. */
    show(which, at) {
      show(which);
      $(which).querySelector(".sheet").scrollTop = 0;
      if (at) $(at).scrollIntoView();
      if (which === "journal") listJournal();
    },
    close() { for (const id of ["inbox", "memory", "journal", "jEntry", "jobSheet"]) shut(id); },
    /** The latest from the core. */
    state(s) { inbox(s); journal(s); },
    memory,
    entries(m) {
      $("jList").innerHTML = m.entries.map((e) => `<button class="item jitem" data-je="${e.id}"><b>${esc(e.title)}</b><span>${esc(e.when)}</span>${e.preview ? `<em>${esc(e.preview)}</em>` : ""}</button>`).join("")
        || none(m.q || m.day ? "No entries match that" : "No entries yet");
    },
    entry(e) {
      reading = e.id;
      $("jeT").textContent = e.title;
      $("jeBody").innerHTML = `<p class="jwhen">${esc(e.when)}</p><div class="jnotes">${esc(e.notes)}</div><details class="jtrans"><summary>What you said</summary><p>${esc(e.transcript)}</p></details>`;
      show("jEntry");
    },
    /** What a job for Claude Code found. */
    job(m) {
      $("joT").textContent = m.title;
      $("joBody").innerHTML = `<div class="md">${md(m.text)}</div>`
        + (m.files.length ? `<h3>Files</h3><p class="hint">On the mini PC, in ${esc(m.folder)}</p><div class="jnotes">${esc(m.files.join("\n"))}</div>` : "");
      show("jobSheet");
      $("jobSheet").querySelector(".sheet").scrollTop = 0;
    },
    /** An entry is new or has been changed. */
    saved(m) {
      if ($("journal").classList.contains("open")) listJournal();
      if (m.id === reading && $("jEntry").classList.contains("open")) send({t: "journal", op: "open", id: m.id});
    },
  };
}
