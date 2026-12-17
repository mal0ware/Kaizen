// Kaizen web client. Plain JavaScript, no build step, nothing from other sites.
//
// Every string from the model or the user is put on the page with textContent,
// never parsed as HTML. tests/test_web_client.py fails if this file uses any of
// the DOM's HTML-parsing properties or eval-like calls, so keep it that way.
"use strict";

const API = "/web/api";
// The daemon refuses state-changing web requests without this header. Another
// site cannot add it to a forged request, which is what makes it a CSRF guard.
const GUARD = { "X-Kaizen": "1" };

const VIEWS = ["chat", "proposals", "held", "traits", "skills", "world", "where"];

const HELP = [
  "/proposals          list pending proposals",
  "/approve <id>       approve a proposal (id prefix is fine)",
  "/reject <id>        reject a proposal",
  "/held               proposals held back by a failed trial",
  "/traits             show learned-voice traits",
  "/skills             show active skills",
  "/world              proactive messages world awareness has proposed (read-only)",
  "/where              which surfaces this conversation has been on",
].join("\n");

function $(id) {
  return document.getElementById(id);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function setStatus(text) {
  $("status").textContent = text || "";
}

async function api(method, path, body) {
  const options = { method, headers: { ...GUARD }, credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const resp = await fetch(API + path, options);
  let data = null;
  try {
    data = await resp.json();
  } catch (_) {
    data = null;
  }
  if (!resp.ok) {
    const detail = data && data.detail ? data.detail : resp.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

// --------------------------------------------------------------------- chat

function addMessage(role, text) {
  const item = el("li", "msg " + role);
  const who = role === "user" ? "you" : role.startsWith("assistant") ? "kaizen" : "";
  if (who) item.appendChild(el("span", "who", who));
  item.appendChild(el("span", "text", text));
  const log = $("log");
  log.appendChild(item);
  log.scrollTop = log.scrollHeight;
  return item;
}

function replaceText(item, role, text) {
  item.className = "msg " + role;
  item.querySelector(".text").textContent = text;
}

async function loadConversation() {
  const session = await api("POST", "/attach");
  clear($("log"));
  for (const m of session.messages) {
    if (m.content) addMessage(m.role === "user" ? "user" : "assistant", m.content);
  }
  await refreshWhere();
}

async function refreshWhere() {
  const where = await api("GET", "/where");
  $("where-line").textContent = where.text;
  $("where").textContent = where.text;
}

async function sendTurn(text) {
  addMessage("user", text);
  const pending = addMessage("assistant pending", "thinking...");
  try {
    const reply = await api("POST", "/messages", { content: text });
    replaceText(pending, "assistant", reply.content);
  } catch (err) {
    replaceText(pending, "assistant error", "turn failed: " + err.message);
  }
  refreshWhere().catch(() => {});
  refreshPendingCount().catch(() => {});
}

// ------------------------------------------------------------ slash commands

async function decideByPrefix(command, prefix) {
  if (!prefix) return "usage: " + command + " <id-prefix>";
  const pending = await api("GET", "/proposals");
  const match = pending.find((p) => p.id.startsWith(prefix));
  if (!match) return "no pending proposal matches '" + prefix + "'";
  const verb = command === "/approve" ? "approve" : "reject";
  const decision = await api("POST", "/proposals/" + encodeURIComponent(match.id) + "/" + verb);
  await refreshPendingCount();
  return decision.note;
}

async function runCommand(line) {
  const [command, ...rest] = line.trim().split(/\s+/);
  const arg = rest.join(" ");
  if (command === "/help") return HELP;
  if (command === "/approve" || command === "/reject") return decideByPrefix(command, arg);
  const view = command.slice(1);
  if (VIEWS.includes(view) && view !== "chat") {
    await showView(view);
    return null;
  }
  return "unknown command " + command + " (try /help)";
}

// -------------------------------------------------------- management views

function proposalCard(p, decidable) {
  const card = el("li", "card");
  card.appendChild(
    el("div", "head", p.id.slice(0, 8) + "  " + p.kind + "  conf " + p.confidence.toFixed(2)),
  );
  card.appendChild(el("p", "summary", p.summary));
  card.appendChild(el("p", "why", "why: " + p.rationale));
  if (p.trial) card.appendChild(el("p", "trial", (decidable ? "measured: " : "held: ") + p.trial));
  if (decidable) {
    const actions = el("div", "actions");
    const approve = el("button", "approve", "approve");
    const reject = el("button", "reject", "reject");
    approve.type = "button";
    reject.type = "button";
    approve.addEventListener("click", () => decide(p.id, "approve", [approve, reject]));
    reject.addEventListener("click", () => decide(p.id, "reject", [approve, reject]));
    actions.append(approve, reject);
    card.appendChild(actions);
  }
  return card;
}

async function decide(id, verb, buttons) {
  buttons.forEach((b) => (b.disabled = true));
  try {
    const decision = await api("POST", "/proposals/" + encodeURIComponent(id) + "/" + verb);
    setStatus("");
    addMessage("system", decision.note);
  } catch (err) {
    setStatus(verb + " failed: " + err.message);
  }
  await renderProposals();
}

function fillList(list, items, render, emptyText) {
  clear(list);
  if (!items.length) {
    list.appendChild(el("li", "empty", emptyText));
    return;
  }
  for (const item of items) list.appendChild(render(item));
}

async function refreshPendingCount() {
  const pending = await api("GET", "/proposals");
  $("pending-count").textContent = pending.length ? String(pending.length) : "";
  return pending;
}

async function renderProposals() {
  const pending = await refreshPendingCount();
  fillList($("proposals"), pending, (p) => proposalCard(p, true), "no pending proposals");
}

async function renderHeld() {
  const held = await api("GET", "/held");
  fillList($("held"), held, (p) => proposalCard(p, false), "nothing held back");
}

async function renderTraits() {
  const traits = await api("GET", "/traits");
  fillList($("traits"), traits, (t) => el("li", "", t),
    "no learned traits yet; approve an instinct to add one");
}

async function renderSkills() {
  const skills = await api("GET", "/skills");
  fillList($("skills"), skills, (s) => {
    const item = el("li");
    item.appendChild(el("span", "name", s.name));
    item.appendChild(document.createTextNode(": " + s.description));
    return item;
  }, "no active skills");
}

async function renderWorld() {
  const world = await api("GET", "/world");
  $("world-note").textContent = world.enabled
    ? "Proposed by world awareness. Read-only: nothing here is sent to you or anyone else."
    : "World awareness is off (set KAIZEN_WORLD_ENABLED=true on the daemon).";
  fillList($("world"), world.messages, (m) => {
    const card = el("li", "card");
    card.appendChild(
      el("div", "head", m.id.slice(0, 8) + "  " + m.kind + "  score " + m.score.toFixed(2)
        + "  " + m.status),
    );
    card.appendChild(el("p", "summary", m.text));
    if (m.reasons.length) card.appendChild(el("p", "why", "why: " + m.reasons.join("; ")));
    return card;
  }, world.enabled ? "nothing proposed yet" : "nothing to show");
}

const RENDER = {
  chat: async () => {},
  proposals: renderProposals,
  held: renderHeld,
  traits: renderTraits,
  skills: renderSkills,
  world: renderWorld,
  where: refreshWhere,
};

async function showView(name) {
  for (const view of VIEWS) {
    $("view-" + view).hidden = view !== name;
  }
  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-pressed", tab.dataset.view === name ? "true" : "false");
  }
  try {
    await RENDER[name]();
    setStatus("");
  } catch (err) {
    setStatus("could not load " + name + ": " + err.message);
  }
  if (name === "chat") $("input").focus();
}

// --------------------------------------------------------------------- start

function start() {
  for (const tab of document.querySelectorAll(".tab")) {
    tab.addEventListener("click", () => showView(tab.dataset.view));
  }

  const form = $("composer");
  const input = $("input");
  const send = $("send");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    send.disabled = true;
    try {
      if (text.startsWith("/")) {
        const out = await runCommand(text);
        if (out) addMessage("system", out);
      } else {
        await sendTurn(text);
      }
    } catch (err) {
      addMessage("system", "error: " + err.message);
    } finally {
      send.disabled = false;
      input.focus();
    }
  });

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  loadConversation()
    .then(() => refreshPendingCount())
    .catch((err) => setStatus("could not reach the daemon: " + err.message));
  input.focus();
}

document.addEventListener("DOMContentLoaded", start);
