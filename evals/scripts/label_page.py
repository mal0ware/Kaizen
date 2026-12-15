"""Build a one-file labelling page from a JSON list of extraction cases.

    python evals/scripts/label_page.py guesses.json labels.html

Each case is {"id", "date", "text", "facts": [{"fact", "needles"}], "verdict"}.
The page shows every message with the pre-filled guesses. The labeller marks
each one right or wrong, fixes facts or keywords where needed, and presses
"Download labels.json". The page keeps the labeller's edits (not the message text) in the browser's
local storage and never sends anything anywhere: it has no network code.

The data is embedded in the page, so keep the HTML wherever the data may live
(for private messages, a git-ignored folder).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Kaizen fact labels</title>
<style>
 body{font:15px/1.45 system-ui,sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#1d1d1f;background:#fafafa}
 h1{font-size:20px;margin:0 0 6px} .help{color:#555;margin:0 0 14px}
 .bar{position:sticky;top:0;background:#fafafa;padding:8px 0;border-bottom:1px solid #ddd;display:flex;gap:12px;align-items:center;z-index:2}
 .card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px 14px;margin:12px 0}
 .card.right{border-left:5px solid #2e7d32}.card.wrong{border-left:5px solid #c62828}.card.fixed{border-left:5px solid #1565c0}.card.skip{opacity:.5}
 .date{color:#777;font-size:13px}.msg{white-space:pre-wrap;margin:4px 0 8px;font-size:16px}
 .fact{display:flex;gap:6px;margin:4px 0}.fact input{font:inherit;padding:3px 6px;border:1px solid #ccc;border-radius:4px}
 .fact .f{flex:2}.fact .n{flex:1}.none{color:#777;font-style:italic}
 button{font:inherit;padding:3px 10px;border:1px solid #bbb;border-radius:5px;background:#f3f3f3;cursor:pointer}
 button.on{background:#333;color:#fff;border-color:#333} .row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
</style></head><body>
<h1>Kaizen fact labels</h1>
<p class="help">Each card is one message and my guess at the lasting facts in it. Press <b>Right</b> if the guess is right,
<b>Wrong</b> if it isn't, or just edit it (that marks it <b>Fixed</b>). Keywords are the words that must show up in what Kaizen
extracts, comma-separated. A card with no facts means "nothing worth remembering". <b>Skip</b> leaves a message out.
Progress saves in this browser. When done, press <b>Download labels.json</b> and leave the file next to this page.</p>
<div class="bar"><span id="count"></span><button id="dl">Download labels.json</button><button id="reset">Reset to my guesses</button></div>
<div id="cards"></div>
<script>
const ORIGINAL = __DATA__;
// Keyed by a hash of the data, so a page built from new guesses starts fresh.
// Only edits are stored (verdict and facts per case id), never message text:
// browsers can share one storage area across all file:// pages.
const KEY = "kaizen-labels-" + "__HASH__";
const fresh = () => JSON.parse(JSON.stringify(ORIGINAL));
let cases = fresh();
const edits = JSON.parse(localStorage.getItem(KEY) || "{}");
cases.forEach(c => { const e = edits[c.id]; if (e) { c.verdict = e.verdict; c.facts = e.facts; } });
const save = () => {
  const out = {};
  cases.forEach(c => { if (c.verdict) out[c.id] = {verdict: c.verdict, facts: c.facts}; });
  localStorage.setItem(KEY, JSON.stringify(out)); count(); };
function count(){ const done = cases.filter(c => c.verdict).length;
  document.getElementById("count").textContent = done + " of " + cases.length + " reviewed"; }
function el(tag, attrs, ...kids){ const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})) { if (k.startsWith("on")) e[k]=v; else e.setAttribute(k,v); }
  for (const k of kids) e.append(k); return e; }
function render(){
  const root = document.getElementById("cards"); root.textContent = "";
  cases.forEach((c, i) => {
    const card = el("div", {class: "card " + (c.verdict||"")});
    card.append(el("div",{class:"date"}, (c.date || "") + "  #" + (i+1)), el("div",{class:"msg"}, c.text));
    if (!c.facts.length) card.append(el("div",{class:"none"},"No lasting fact."));
    c.facts.forEach((f, j) => {
      const fi = el("input",{class:"f",value:f.fact}); const ni = el("input",{class:"n",value:f.needles.join(", ")});
      fi.oninput = () => { f.fact = fi.value; mark(c, "fixed", card); };
      ni.oninput = () => { f.needles = ni.value.split(",").map(s => s.trim().toLowerCase()).filter(Boolean); mark(c, "fixed", card); };
      card.append(el("div",{class:"fact"}, fi, ni, el("button",{onclick:()=>{c.facts.splice(j,1); c.verdict="fixed"; save(); render();}},"remove")));
    });
    const row = el("div",{class:"row"});
    for (const v of ["right","wrong","skip"]) row.append(el("button",{class: c.verdict===v ? "on" : "", onclick:()=>{c.verdict = c.verdict===v ? "" : v; save(); render();}}, v[0].toUpperCase()+v.slice(1)));
    row.append(el("button",{onclick:()=>{c.facts.push({fact:"",needles:[]}); c.verdict="fixed"; save(); render();}},"+ fact"));
    card.append(row); root.append(card);
  });
  count();
}
function mark(c, v, card){ c.verdict = v; card.className = "card " + v; save(); }
document.getElementById("dl").onclick = () => {
  const blob = new Blob([JSON.stringify(cases, null, 1)], {type: "application/json"});
  const a = el("a",{href: URL.createObjectURL(blob), download: "labels.json"}); a.click(); };
document.getElementById("reset").onclick = () => { if (confirm("Throw away your edits?")) { cases = fresh(); save(); render(); } };
render();
</script></body></html>
"""


def build(cases: list[dict]) -> str:
    # No "<" at all inside the script block, so no message text ("</script>",
    # "<!--<script") can end it or change how the HTML parser reads it.
    data = json.dumps(cases, ensure_ascii=False).replace("<", "\\u003c")
    digest = hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]
    return PAGE.replace("__HASH__", digest).replace("__DATA__", data)


def main(src: str, dst: str) -> None:
    cases = json.loads(Path(src).read_text(encoding="utf-8"))
    Path(dst).write_text(build(cases), encoding="utf-8")
    print(f"wrote {dst} ({len(cases)} cases)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
