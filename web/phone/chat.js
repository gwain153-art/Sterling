// The phone's chats, like the Claude app: start a new one, or open, rename or delete a past one. Each keeps its own
// conversation and all share Sterling's memory. Chat 0, "Hey Sterling", is where spoken chats carry on: it can't be deleted.
// The talk button asks in whichever chat is open here, so everything he asks is in one place.
import {esc} from "/s/shared/link.js";
import {chatLog, sendOnEnter} from "/s/shared/chatlog.js";
import {when} from "/s/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const CHAT_KEY = "sterling.chat", PRIV_KEY = "sterling.private";
const read = (k) => { try { return localStorage.getItem(k) || ""; } catch { return ""; } };
const keep = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private browsing */ } };

/** send(msg): to the core. toast(text). onShow(open): the page opened or closed. */
export function makeChat({send, toast, onShow = () => {}}) {
  const page = $("chatPage"), box = $("chat"), sheet = $("chats");
  const log = chatLog(box, {cls: (role) => `msg ${role === "user" ? "me" : "st"}`, onBusy: (on) => $("bar").classList.toggle("busy", on)});
  let list = [], shown = 0, editing = null, deleting = null;
  let want = Number(read(CHAT_KEY)) || 0;                    // the chat to come back to after a reconnect (which shows Hey Sterling first)
  let kept = read(PRIV_KEY) === "1", hidden = false;         // his own switch, beside the message box; and Private mode, which hides everything from the wall
  const isPrivate = () => kept || hidden, extra = () => (isPrivate() ? "priv" : "");
  const wants = (id) => { want = id; keep(CHAT_KEY, String(id)); };
  const mine = (m) => (m.chat || 0) === shown;

  function open() { if (page.hidden) { page.hidden = false; onShow(true); } unread(false); log.end(); }
  function close() { $("inp").blur(); if (!page.hidden) { page.hidden = true; onShow(false); } }
  function unread(on) { document.querySelector("#chatBtn .unread")?.classList.toggle("on", on); }
  function say(text) { send({t: "say", text, private: isPrivate(), chat: shown}); }
  function draw() {
    $("ctitle").textContent = (list.find((c) => c.id === shown) || {}).title || "Hey Sterling";
    $("chatList").innerHTML = list.map((c) => {
      const head = `<button class="open" data-c="open"><b>${esc(c.title)}</b><span>${esc(c.when ? when(c.when) : "No messages yet")}${c.default ? ", by voice" : ""}</span></button>`;
      if (editing === c.id) return `<div class="item chat" data-id="${c.id}"><input aria-label="Chat name" value="${esc(c.title)}" maxlength="80">`
        + `<div class="acts"><button data-c="cancel">Cancel</button><button class="yes" data-c="save">Save</button></div></div>`;
      if (deleting === c.id) return `<div class="item chat" data-id="${c.id}">${head}<span class="ask-del">Delete this chat? Its messages go; what Sterling learned stays in memory.</span>`
        + `<div class="acts"><button data-c="cancel">Cancel</button><button class="yes" data-c="really">Delete</button></div></div>`;
      return `<div class="item chat${c.id === shown ? " cur" : ""}" data-id="${c.id}">${head}`
        + (c.default ? "" : `<div class="acts"><button data-c="rename">Rename</button><button data-c="delete">Delete</button></div>`) + "</div>";
    }).join("");
    $("chatList").querySelector("input")?.focus();
  }
  function drawPrivate() {
    $("wall").classList.toggle("private", isPrivate());
    $("wall").setAttribute("aria-label", `Show chats on the wall: ${isPrivate() ? "off" : "on"}`);
    $("inp").placeholder = isPrivate() ? "Ask Sterling (private)" : "Ask Sterling";
  }
  const pick = () => { editing = deleting = null; draw(); sheet.classList.add("open"); };
  const done = () => sheet.classList.remove("open");

  $("back").addEventListener("click", close);
  $("ctitle").addEventListener("click", pick);
  $("chatsBtn").addEventListener("click", pick);
  $("closeChats").addEventListener("click", done);
  $("newChat").addEventListener("click", () => { send({t: "chat", op: "new", private: isPrivate()}); done(); open(); });
  $("stop").addEventListener("click", () => send({t: "stop", chat: shown}));
  box.addEventListener("touchstart", () => $("inp").blur(), {passive: true});       // reading: put the keyboard away
  sendOnEnter($("inp"), $("bar"));
  $("bar").addEventListener("submit", (e) => { e.preventDefault(); const text = $("inp").value.trim(); $("inp").value = ""; if (text) say(text); });
  $("wall").addEventListener("click", () => {
    if (hidden) return toast("Private mode is on, so nothing of yours goes on the wall");
    kept = !kept;
    keep(PRIV_KEY, kept ? "1" : "0");
    drawPrivate();
    toast(kept ? "Private: chats stay off the wall" : "Chats show on the wall");
  });
  sheet.addEventListener("click", (e) => {
    if (e.target === sheet) return done();
    const b = e.target.closest("[data-c]"), it = b && b.closest(".item.chat");
    if (!it) return;
    const id = Number(it.dataset.id), act = b.dataset.c;
    if (act === "open") { wants(id); send({t: "chat", op: "open", id}); done(); open(); }
    else if (act === "rename") { editing = id; deleting = null; draw(); }
    else if (act === "delete") { deleting = id; editing = null; draw(); }           // asks first
    else if (act === "really") { send({t: "chat", op: "delete", id}); deleting = null; }
    else if (act === "save") {
      const title = it.querySelector("input").value.trim();
      if (title) send({t: "chat", op: "rename", id, title});
      editing = null; draw();
    } else { editing = deleting = null; draw(); }
  });
  $("chatList").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) e.target.closest(".item").querySelector('[data-c="save"]').click(); });
  drawPrivate();

  return {
    get open() { return !page.hidden; }, get shown() { return shown; },
    log, mine, extra, say, unread, show: open, close, end: () => log.end(),
    /** Is Private mode on? Then nothing he types here goes to the wall either. */
    private(on) { if (on !== hidden) { hidden = on; drawPrivate(); } },
    /** One chat's messages: Hey Sterling on connecting, or the one just opened. */
    history(m) {
      shown = m.chat || 0;
      if (shown) wants(shown);                               // a new chat is the one to come back to
      log.clear(m.messages.length ? "" : `<div class="empty-chat" data-empty>${shown ? "New chat. Sterling still knows you." : "Nothing yet"}</div>`);
      m.messages.forEach((x) => log.add(x.role, x.text, {extra: x.private ? "priv" : ""}));
      log.end();
      draw();
    },
    chats(m) {
      list = m.chats || [];
      if (!list.some((c) => c.id === want)) wants(0);        // deleted
      if (want !== shown) send({t: "chat", op: "open", id: want});
      draw();
    },
  };
}
