// The light markdown Sterling writes in chats, as safe HTML: everything is escaped first, and only these marks become tags.
import {esc} from "/s/classic/shared/link.js";

// links: false shows a link's address instead of a tappable link (the wall has no browser tabs to open it in).
function inline(t, links) {
  const code = [];
  t = t.replace(/`([^`\n]+)`/g, (_, c) => `\u0000${code.push(c) - 1}\u0000`);
  t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, a, u) => (links ? `<a href="${u}" target="_blank" rel="noopener noreferrer">${a}</a>` : `${a} (${u})`));
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*\w])\*([^*\s][^*\n]*)\*(?![*\w])/g, "$1<i>$2</i>");
  return t.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${code[i]}</code>`);
}
const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

export function md(text, {links = true} = {}) {
  const lines = esc(String(text || "").replace(/\u0000/g, "")).split("\n"), out = [];
  const L = (t) => inline(t, links);
  let para = [], list = null;
  const flush = () => { if (para.length) out.push(`<p>${para.map(L).join("<br>")}</p>`); para = []; };
  const endList = () => { if (list) out.push(`<${list.tag}${list.tag === "ol" ? ` start="${list.start}"` : ""}>${list.items.map((x) => `<li>${L(x)}</li>`).join("")}</${list.tag}>`); list = null; };
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (/^\s*```/.test(l)) {
      flush(); endList();
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      out.push(`<pre><code>${code.join("\n")}</code></pre>`);
      continue;
    }
    const li = l.match(/^\s*(?:([-*•])|(\d{1,3})[.)])\s+(.*)$/), h = l.match(/^#{1,6}\s+(.*)$/);
    if (li) {
      flush();
      const tag = li[1] ? "ul" : "ol";
      if (list && list.tag !== tag) endList();
      list = list || {tag, start: Number(li[2] || 1), items: []};
      list.items.push(li[3]);
    } else if (l.includes("|") && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1] || "")) {
      flush(); endList();
      const head = cells(l), rows = [];
      i++;
      while (i + 1 < lines.length && lines[i + 1].includes("|")) rows.push(cells(lines[++i]));
      out.push(`<div class="tbl"><table><tr>${head.map((c) => `<th>${L(c)}</th>`).join("")}</tr>${rows.map((r) => `<tr>${r.map((c) => `<td>${L(c)}</td>`).join("")}</tr>`).join("")}</table></div>`);
    } else if (h) { flush(); endList(); out.push(`<p class="h">${L(h[1])}</p>`); }
    else if (!l.trim()) { flush(); if (!/^\s*(?:[-*•]|\d{1,3}[.)])\s+/.test(lines[i + 1] || "")) endList(); }
    else if (list && /^\s{2,}/.test(l)) list.items[list.items.length - 1] += " " + l.trim();
    else { endList(); para.push(l); }
  }
  flush(); endList();
  return out.join("");
}

/** The same text without its marks, for captions. */
export const plain = (t) => String(t || "").replace(/```[^\n]*\n?/g, "").replace(/\*\*([^*\n]+)\*\*/g, "$1").replace(/`([^`\n]+)`/g, "$1")
  .replace(/^#{1,6}\s+/gm, "").replace(/\[([^\]\n]+)\]\(https?:[^\s)]+\)/g, "$1");
