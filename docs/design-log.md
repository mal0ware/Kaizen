# Kaizen — Design Log

A chronological record of design decisions: what was discussed, what was decided, what changed, and *why*. The goal is a bulletproof, auditable design — anyone (including a future Kaizen working on itself) can read this and understand not just the current design but the reasoning and the discarded alternatives.

> **Scope note:** this log captures the *design* conversation only. Unrelated personal context from the discussions that produced these decisions is deliberately excluded for privacy. Decisions, rationale, and trade-offs are recorded; off-topic material is not.

> **Convention:** every settled decision also gets an ADR in [decisions/](decisions/). This log is the narrative; ADRs are the structured record. When a decision changes, update the relevant ADR's status and add a dated entry here explaining the change.

---

## 2026-05-26 — Project created

- Kaizen established as a project **separate** from the Hermes trading platform, to avoid the three-way name collision (Hermes trading platform / Nous's Hermes Agent / this). Repo lives at `Github Stuff/Kaizen`, a sibling of Hermes.
- Name chosen for meaning: *kaizen* = continuous incremental improvement, matching the self-improving premise.

## 2026-05-26 — Upstream evaluation (Hermes Agent vs OpenClaw)

- Cloned and compared both harnesses (see [research/upstream-evaluation.md](research/upstream-evaluation.md)).
- **Hermes Agent** — Python, MIT, depth/self-improvement, no reported CVEs, clean modular subsystems. **OpenClaw** — huge TS/Node monorepo, breadth, desktop apps, historical CVEs from its large surface area.
- **Decision:** model Kaizen on Hermes Agent's design (Python, self-improving loop, agent-curated memory) rather than OpenClaw's breadth-first approach.

## 2026-05-26 — Language & performance (ADR 0001)

- Considered building in C++/Rust for speed, especially for local models.
- **Resolved:** a harness is **I/O-bound** — it waits on the GPU or network — so harness language barely affects inference speed; that speed lives in the inference engine (llama.cpp/vLLM, already native). Decision: **Python orchestration, Rust/C++ for proven hot paths** via bindings, batched at the boundary, **after profiling**. Rust preferred for new native modules (safety, clean PyO3 bindings, already used in Hermes).

## 2026-05-26 — From "fork" to "clean reimplementation"

- Initially framed as forking Hermes Agent. I decided to write my own implementation and use Hermes Agent as a design reference.
- **Clarified the legal reality:** copying MIT code requires retaining the copyright notice; *reimplementing the ideas* in fresh code owes nothing (architecture/concepts aren't copyrightable).
- **Decision:** Kaizen is a **clean reimplementation** — study the upstreams as reference, write our own code, copy no source. `NOTICE.md` retired accordingly. (If any third-party code is ever vendored, add its notice at that time.)

## 2026-05-26 — Memory architecture (ADR 0002)

- Hermes's flat `MEMORY.md`/`USER.md` + lexical FTS5 search identified as the weakest link (keyword-only recall; hard size cap forces forgetting).
- **Decision:** structured facts + **semantic** recall (`pgvector`) + **tiered** memory (hot/warm/cold, no hard-forget) on Postgres/Redis (Vixen's stack). Plus **ambient background learning** — a scribe distills the stream into memory passively, because Mal dislikes conversation-as-training; using Kaizen and teaching it are decoupled.

## 2026-05-26 — Identity & relationship graph (ADR 0003)

- Requirement sharpened: identity must be **platform-agnostic** (not Discord-bound), must model **absent** people (characters everyone discusses), must separate **reputation from reality**, and must handle **multiple accounts per person** and **same name ≠ same person**.
- **Decision:** Entity / Account / Belief model. Objective facts on the entity; each observer's POV on that observer's belief edges. Entity resolution as an ongoing, confidence-scored, reversible background job. Discord snowflake is one signal among many.
- **Constraint:** profiling of *other* people is sensitive; default-scope deep profiling to the operator.

## 2026-05-26 — Headless core, surfaces & continuity (ADR 0004)

- Requirements: use it in a "pretty" terminal like Claude Code; reach it from any machine; move a conversation Discord↔terminal; keep one understanding across concurrent live conversations.
- **Decision:** **headless core** (no UI) + thin **surfaces** (Discord gateway, Rich/prompt_toolkit terminal UI, later web). Sessions owned by the core so any surface can attach and context stays unified. Discord surface gets its own bot identity, shares Vixen's infra.

## 2026-05-26 — Real-time response & thinking (ADR 0005)

- Requirements: respond at conversational pace, verify facts, and know when to "think longer" (like Claude's extended thinking).
- **Decision:** per-message cheap local **triage** → **fast path** (quick local reply) vs **slow path** (frontier + extended thinking + fact verification against memory). Latency budget with typing/interim acks. Orchestration applied to latency and depth.

## 2026-05-26 — Model strategy & setup (ADR 0006)

- Requirements: local + cloud options; Anthropic API key as Mal's primary; must work without a paid subscription; one-time-consent auto-setup of a local model (no manual configuration).
- **Decision:** multi-provider with graceful degradation to local; **one-time consent** flow that detects hardware, picks a model size, installs Ollama, pulls a model, and wires it up.

## 2026-05-26 — Deployment target & infra constraint

- **Hetzner** chosen as the VPS. Reuse Vixen's stack (Python, `discord.py`, Postgres, Redis).
- **Open decision:** local models need a GPU that a cheap Hetzner VPS lacks. Options recorded in [architecture.md#deployment](architecture.md#deployment); leaning toward core-on-Hetzner + local inference on a home GPU box over Tailscale/Twingate. **To be settled before the MVP build.**

## 2026-05-26 — Compute topology resolved (ADR 0007)

- Settled the GPU question left open above. **Decision:** always-on core on a cheap (no-GPU) Hetzner box + the operator's home desktop (RTX 3080 / i9-13900k / 64GB) as an **on-demand GPU worker** + cloud as both the always-available floor and the heavy (Tier-2/Opus) thinker.
- **Tailscale** (WireGuard mesh) links VPS ↔ home worker privately. **Wake-on-LAN** via an always-on home-LAN relay (router/Pi) wakes the desktop on demand; cloud-first response + queued local jobs hide wake latency.
- Model routing tiers: Tier 0 local (free, high-volume) / Tier 1 cheap cloud / Tier 2 frontier (rare, hard). Worker pool distributes *jobs*, not a single model's layers.
- **No hardware purchase required** to start; dedicated home server deferred until usage justifies. VPS not yet purchased.

## 2026-05-26 — Worker hardware & relay confirmed

- Home worker confirmed: RTX 3080 **10GB**, i9-13900K, 64GB, Win 11 Pro. Local sweet spot = 7–8B 4-bit for Tier-0.
- Wake relay decided: **Raspberry Pi** (router WoL unconfirmed). Flipper Zero considered and rejected — it's an RF/NFC multitool, not an always-on networked relay.

## 2026-05-26 — Viability, tooling, integration & scale (ADRs 0008–0013)

- **Cost/billing (ADR 0008):** Max ($200) is separate from metered API. Strategy: local-first funnel (~$0.50/M electricity) for the bulk; Max-via-Claude-Code for the operator's personal lane; metered API only for autonomous/multi-user traffic (don't route the public bot through the personal sub — ToS + rate limits). Disciplined run-rate ~$55–120/mo; Opus is the swing.
- **Tools (ADR 0009):** web search, YouTube transcripts, financial (OpenBB), doc RAG — all **Python** (I/O-bound; C++ buys nothing and OpenBB is Python). Clean-reimpl from upstream patterns, built against a core tool interface *after* the skeleton — not standalone now. Pushed back on writing tools in C++ now as premature + misapplied.
- **Hermes integration (ADR 0010):** observability + journaling + RiskAdvisory voice + **adversarial analyst** (challenge theses, surface blind spots) + alerting. HARD WALL: never executes, moves money, or touches the validation gate. Advisor, not oracle.
- **World-awareness (ADR 0011):** world feed + relevance model + temporal model + high-bar proactive initiation (can break silence on important events).
- **Scale (ADR 0012):** millions of messages = one-time local backfill → pgvector RAG + tiered summaries (an indexing problem, not a context problem). Multi-party (~10 talkers) is the hard ML/UX part. **Privacy:** facts are scoped per person and a server channel recalls nothing learned about anyone (ADR 0003); a backfill needs the people in the server to be told first.
- **Hardware (ADR 0013):** Hetzner CPX41 (16GB, Ashburn) core; Pi 5 wake relay. Pis are non-modular SoCs; a growable home node would be a mini-PC/SFF build, not a Pi.
- **Interjection governor (ADR 0005 update):** draft → re-check relevance against the latest messages right before sending → send only if it still meaningfully contributes.

## 2026-05-26 — Roadmap replaced with a non-phased design plan

- Operator preference: **no phased / numbered / staged roadmaps.** Reason: execution is driven via Claude Code, which branches off completed tasks rather than following a linear plan, so phased roadmaps are wasted effort. Replaced `roadmap.md` with [design-plan.md](design-plan.md) — a component-by-component plan (purpose / method / structure / connections / expected) plus end-to-end data-flow, with no implied order.

## 2026-05-26 — First real provider + tool (implementation)

- Implemented the **API-key Anthropic provider** (real message/tool mapping with tool_use/tool_result matched by id, plus optional extended thinking) and a **Claude Code provider** that shells out to the `claude` CLI so usage draws on the $200 Max plan (text-only personal lane; metered API is the fallback and the structured-tool-use path). A `build_router` factory wires the billing strategy (ADR 0008).
- Core change for real tool loops: added `ToolCall.id` and `Message.tool_call_id`; the loop now records the assistant tool-use turn before tool results (real providers require it).
- Added tool **run-location** + `TransientToolError`, and the **YouTube transcript tool** built around the ytmerge failures: `RESIDENTIAL` routing, block-vs-no-captions classification (by exception type name), a swappable fetcher, and caching (ADR 0009).
- Verified pure logic with unit tests; live API/CLI/YouTube paths need keys / a residential IP and were not run here.

## 2026-05-26 — North star: self-design

- Once Hetzner + local models + core + Discord + terminal are up, point Kaizen at its own design problems, using these docs as its working substrate, so it helps design itself — gated proposals only. Detailed in [design-plan.md](design-plan.md).

## 2026-12-16: Identity graph wired in, and the owner's conversation follows them between surfaces

Two changes built on separate branches and merged, plus the fix that makes them work together.

**Identity graph**

- Until now `kaizen/identity/` had the ADR 0003 data model and an in-memory store that nothing called, so every speaker was "user" and two people in one Discord channel shared one pool of facts.
- **Attribution:** the loop ties each incoming message to an account keyed by `(surface, author_id)`, with `local` when there is no author id. A new key gets a new entity, linked with confidence 1.0. Display names update the account's handle and are never used to find or merge entities, so two users called the same thing stay two entities.
- **Facts:** the scribe splits new turns by speaker and extracts each speaker's turns on their own, so "user" in the extractor's output always means one person. Facts about the speaker are stored with subject `entity:<id>` and added to the entity's profile. Facts about someone else become the speaker's belief about an absent entity that only that speaker's mentions can find. Reputation stays off the entity's own facts, as the ADR requires.
- **Prompt:** the context engine adds a short "who you are talking to" block (name, platform, a few observed facts, and what the speaker said about anyone named in the current message) and passes the speaker's subjects to memory search. All three memory stores accept a `subjects` filter. Other people's opinions of the speaker are left out of the prompt.
- **Old facts:** facts stored before this carry the subject `user`. They came from the operator, so only the entity holding the terminal's `cli`/`local` account recalls them. Linking a Discord account to that entity gives it access too.
- **Reversible links:** `link`/`unlink` re-point one account; `merge`/`unmerge` join two entities by setting `merged_into` on the absorbed one, so accounts and facts never move and an unmerge restores the old state exactly. Every change goes into an event log.
- **Storage:** the graph is saved as `identity.json` in the state folder on every change, next to the other self-state, instead of the Postgres tables the ADR describes. Those can come later behind the same `StateStore` methods.

**Cross-surface sessions**

- Until now the terminal and the Discord bot shared memory, traits and the approval queue through the daemon, but not the conversation: each REPL start opened a new session and Discord kept one session per channel. Moving from the terminal to Discord meant starting over.
- **Decision:** the daemon resolves a conversation key for each turn. The owner in a private place (the terminal, a Discord DM) always gets the one `owner` conversation. Anyone else in a private place gets their own (`discord:user:<id>`). A server channel keeps one conversation per channel, owner included. Surfaces call `POST /sessions/attach` with who is talking and where; the old `POST /sessions` still works and makes a private, unkeyed session, which is safe only under the localhost trust model the whole API relies on.
- **Owner mapping is config:** `KAIZEN_OWNER_DISCORD_IDS` lists the owner's Discord ids; the terminal user is the owner unless `KAIZEN_TERMINAL_IS_OWNER=false`.
- **Why server channels are left out:** private terminal talk should not show up in a public channel because the owner mentioned the bot there.
- Sessions record their key and every surface that has sent a turn. Both are saved in the existing session snapshots, so the owner conversation survives a daemon restart, and older snapshots load unchanged. `/where` in the REPL and `!where` on Discord list the surfaces.
- Embedded mode (no daemon) keeps its own conversations per process, so history does not cross surfaces there.

**Making them work together**

- With one owner session fed from several surfaces, the session's surface no longer says where a message came from. Each message now carries the surface that sent it (the `surface` field of the posted turn, saved in the snapshot), and the account key uses it, falling back to the session's surface for older messages and embedded sessions.
- The owner in the terminal and the owner in a DM are still two accounts. At startup the ids in `KAIZEN_OWNER_DISCORD_IDS` are joined to the operator's entity with confidence 1.0, so facts the owner states on one surface are recalled on the other. A Discord account seen before it was listed has its entity merged into the operator's, so facts learned there come along; one not seen yet is linked directly. This is only done when the terminal user is the owner. Each change is logged with its own reason, and an id taken off the list is unmerged (or unlinked) at the next start. Non-owners are never joined.
- **Shared places recall nothing private.** A review probe found the owner's fact and "they are the operator" in the prompt when the owner spoke in a server channel: recall was scoped by speaker but not by place. Sessions now record whether they are shared (a server channel, set when the daemon attaches or the embedded bot opens a channel session; older snapshots with a channel key load as shared). In a shared session no facts are recalled at all and the speaker block holds only a name and a platform. The `sessions-owner-server-channel` row checks this against a fact that is really stored. The tradeoff: someone who only ever talks to Kaizen in server channels gets no personalization at all, because nothing about them is recalled there; they have to DM it for that. Saved sessions with no key and no flag that came from Discord load as shared, and without an identity graph nothing is recalled, so the unclear cases fail closed.
- **Legacy facts:** facts stored before entities carry the subject `user` and only the source `scribe`, and the Discord bot stored every Discord user's facts that way, so their origin can't be told apart. They go to the operator, in private places only, and may include what other Discord users said.
- **Mentions and unmerge:** the scribe files a mention under the speaker's own entity, not the merged one, so an unmerge gives each side back the mentions it made.
- **The graph file:** an unreadable `identity.json` is moved aside as `identity.corrupt-<time>.json` with a warning and Kaizen starts with an empty graph. The event log keeps the newest 1,000 changes plus the latest deliberate change to each account and entity. Each process holds its own copy and writes the whole file, so two embedded processes on one state folder don't share it (last writer wins); the daemon is the supported multi-surface setup. A file lock would only stop torn writes, which the atomic replace already prevents, so none was added.
- Memory recall does not leak the owner's facts to other people: recall is scoped to the speaker's entity, and the new eval row checks that another user's DM gets neither the owner's turns nor the owner's fact.
- The eval harness now sends every surface turn (`say` with `surface`) through the real daemon API. The identity rows run as DMs, where scoping is what keeps people apart in one shared memory store.
- **Not built:** automatic resolution (writing style, explicit "this is my alt" cues) and an operator command for linking.
- Evals: three `identity` rows, four `sessions` rows and one row across both (`sessions-identity-owner-recall`), all passing in mock mode.

## 2026-12-16: Fact-verified reasoning, first cut

ADR 0005 says the slow path verifies facts against memory before asserting them, and on low confidence or a conflict thinks longer, searches or asks instead of guessing. ADR 0002 says conflicting facts resolve by recency and confidence. The research notes from 2026-12-15 add the constraint that shaped this: models of 7-8B are poor at checking their own work, so the check has to be a program, not the model grading itself.

- **What runs:** `kaizen/core/factcheck.py`. After the model drafts a reply and before it is stored or sent, the loop pulls out what the reply says about the speaker ("your favourite colour is blue", "you are 34 years old"), looks each claim up in that speaker's stored facts, and compares in code. Questions and hedged sentences ("maybe", "if", "might") are not claims. At most five claims per reply are checked.
- **Lookup is identity-scoped:** the same `recall_subjects` the context engine uses, so another person's facts never verify or contradict a claim. Each result is filtered by subject a second time after the search. Anything the speaker says about themselves in the message being answered ("my colour is green now") counts as the newest fact, since the scribe has not stored it yet.
- **Comparison:** attributes match when their words agree once qualifiers like "favourite" or "name" are dropped ("dog's name" matches "dog"; "name" does not match "dog name"). Values are compared as dates (year, month, day, ignoring a year only one side gives), then as numbers, then as normalised words, where one side containing the other counts as agreement. The newest matching fact is the reference.
- **Verdicts:** `supported` (the reply gets a note citing the fact and the date it was told), `conflict` (a note saying what the speaker said and when, and that the reply's value is wrong) or `unverified` (nothing on record). An unverified claim is only called out when the reply presented it as a memory ("you told me ..."); otherwise "your best bet is to restart" would get a note. The notes go under a "Checked against what you've told me:" line, and the scribe ignores everything after that line so it doesn't learn facts from its own notes.
- **Recorded in the turn:** the reply `Message` has a new `fact_check` field holding the report (status, reason, extractor, each claim with its verdict, stored value and date, counts, time taken). It is saved in session snapshots. The eval harness reads it with two new checks, `fact_check` and `fact_check_status`.
- **Never in shared places:** in a server channel the check is skipped, since citing a private fact there would leak it. Without an identity graph it is skipped too.
- **Config:** `KAIZEN_FACT_CHECK` (default on: pattern matching plus one memory search per claim, no model call) and `KAIZEN_FACT_CHECK_CLAIMS` (`rules`, the default, or `model`, which asks the LOCAL model to list the claims as JSON on replies that mention the speaker; the model never decides whether a claim is true). A check that throws leaves the reply as drafted.
- **Evals:** four mock rows in `10-factcheck.toml` (first named `9-factcheck.toml`): a contradicting reply is corrected, a matching one is cited, another user's facts are never used (user_b's own green beats user_a's newer blue, and user_c with no facts gets "unconfirmed"), and nothing is checked in a server channel. A unit test runs all four with the feature off and expects each to fail; the scoping row also fails when the lookup is given every subject.

**Not built yet**

- Acting on a conflict before replying. The ADR wants Kaizen to think longer, search or ask; this cut corrects the reply with a note after the fact. Re-drafting with the conflict in the prompt (or escalating to the slow path) is the next step.
- Checking claims that are not about the speaker (world facts, things about other people). Those need world awareness or the belief edges from ADR 0003.
- Claim patterns beyond "your X is/are/was Y" and age. The rules miss "you live in Lisbon" or "you have two cats"; the `model` extractor covers more but has not been measured on a real local model.
- Confidence and decay. Facts carry a confidence, but the check only uses it to break ties on equal timestamps, and nothing lowers a low-confidence fact's weight.
- Feeding results back into learning: a conflict could become a proposal to update or retire a stale fact.
- A live-mode measurement of how often a 7B reply trips the rules, and how often the notes are wrong.

## 2026-12-17: A web client, served by the daemon on this machine

- ADR 0004 listed a web pane as later, and until now it did not exist. `python -m kaizen serve` now serves a small page at `/` (`kaizen/surfaces/web.py`, files in `kaizen/surfaces/web_static/`): plain HTML, CSS and JavaScript, no build step, nothing loaded from another site.
- **What it does:** it attaches to the owner's conversation as surface `web`, private, so the terminal, the owner's Discord DMs and the browser share one history. It sends turns and shows the replies. The service has no streaming endpoint, so a reply appears whole when the turn ends, after a "thinking..." line. It has the terminal's views as tabs (pending proposals with approve and reject buttons, held proposals, traits, skills, where) and the same slash commands typed into the chat box.
- **Who the browser is:** turns go in with author `local` on surface `web`. Before its first turn the `web`/`local` account is linked to the operator's entity (only when the terminal user is the owner, and never twice; not at startup, so an idle daemon holds no people), so facts said in the terminal are recalled in the browser. `Owners.is_owner` treats `web` like `cli`: owner unless `KAIZEN_TERMINAL_IS_OWNER=false`, in which case the browser gets its own `web:user:local` conversation.
- **Trust model:** the API already trusts anyone who can reach it on this machine. A browser adds one more risk, other sites the owner visits, so the web client adds these checks:
  - It is installed only when the daemon listens on a loopback address (`KAIZEN_SERVICE_HOST`), and can be turned off with `KAIZEN_WEB_CLIENT=false`. Its pages and routes answer only to a loopback `Host`, which stops DNS rebinding.
  - Every state-changing request under `/web/api` needs `X-Kaizen: 1`. Another site cannot add a custom header without a CORS preflight, and the daemon allows no cross-origin requests.
  - On every route, the plain API included, a state-changing request that a browser marks cross-site (`Sec-Fetch-Site`) or that carries a non-loopback `Origin` is refused. Before this, a page on any site could have posted to `/proposals/{id}/approve` while the daemon ran. The terminal and the Discord bot send neither header, so they are unaffected.
  - Pages carry a strict Content-Security-Policy (`default-src 'none'`, script and style from the page's own origin only, `frame-ancestors 'none'`) plus `nosniff`, `no-referrer` and `DENY` framing. The script puts every string on the page with `textContent`; a test reads the script and fails on `innerHTML` and the other HTML-parsing sinks, and another checks the page has no inline script, handlers or styles.
- **Approvals:** the approve and reject logic moved out of `service/app.py` into `service/decisions.py`, and both the API's `/proposals/{id}/approve` and the web buttons call it, so a decision from the browser passes through the same queue, approval gate and apply step as `/approve` in the terminal. The model has no tool that reaches it. An unknown id is now a 404 on both instead of an error.
- **Rejected:** serving the existing API routes to the page directly. Those let the caller name any surface and author, so a page could attach as someone else's Discord DM; the web routes fix the speaker server-side.
- **Tests and evals:** `tests/test_web_client.py` (serving, headers, host check, the CSRF header, cross-site refusal on the plain API, the shared owner conversation, the operator link, approve and reject through the gate, and static checks on the page and script). Two eval rows in a new `web` group send turns through the web routes: `web-owner-shares-terminal` (history, recall and the operator speaker block carry over from the terminal) and `web-not-for-others` (another user's DM sees none of it).
- **Not built:** streaming replies, a way to reach the page from another device (it is loopback only by design; that would need real authentication first), and live updates when another surface adds a turn (the page shows them on reload).

## 2026-12-16: World awareness, offline core (ADR 0011)

`kaizen/world/` was a stub. It now has the four pieces the ADR names, built so they run and test with no network at all. Everything is off unless `KAIZEN_WORLD_ENABLED=true`.

- **Feed:** a `FeedSource` interface and a file source that parses RSS 2.0 and Atom from disk (one file or a folder, `KAIZEN_WORLD_FEED_DIR`). Feed text is untrusted: documents that declare a DTD or entities are refused before parsing, markup is stripped, and nothing in an item is read as an instruction. `HttpFeedSource` is only a placeholder. It refuses to be built unless `KAIZEN_WORLD_ALLOW_NETWORK=1`, and with that set its `fetch` still raises, because no fetcher is written. `build_world` never adds one.
- **Relevance:** deterministic. Interests are the watchlist (`KAIZEN_WORLD_WATCHLIST`, phrases, weight 1.0) and words from the operator's own facts (weight 0.7). A title hit counts in full, a summary-only hit 0.6 of that, the sum is capped at 1.0, and a recency factor keeps items at full weight for 12 hours, then halves every 24 hours and drops them after 72. The operator's facts come from the profile of the entity holding the terminal account and from memory recall with that entity's subjects, the same scoping the context engine uses, so another person's facts never count. With no operator entity only the watchlist counts, and scoring never creates one. A local-model rating can be blended in (`KAIZEN_WORLD_MODEL_RELEVANCE`), off by default and only asked about items something already matched.
- **Temporal model:** a small date parser (ISO dates, "Dec 20", "20 December 2027", "tomorrow", "in 3 days", "in two weeks", "next Friday"; a date without a year is the next one, unless it fell in the last 60 days). Dates come from the operator's own messages in private conversations, noted by the context engine, and from feed items that scored at least 0.4. Events are kept with their date, deduplicated on owner, title and date, and saved in `<state_dir>/world/events.json`. `upcoming(n_days)` lists them. The context engine adds a "Coming up for the operator" block with up to three events inside `KAIZEN_WORLD_CONTEXT_DAYS` (14), in the operator's private conversations only. Other people's messages are never read for dates, and shared channels get no block.
- **Initiation policy:** a candidate (a relevant item, or an event due within `KAIZEN_WORLD_EVENT_LEAD_DAYS`, 2) may open a conversation only if it was never proposed before (items keyed by normalised title, so one story from two feeds counts once), scores at least `KAIZEN_WORLD_INITIATION_BAR` (0.65), is outside quiet hours in `KAIZEN_TIMEZONE` (`KAIZEN_WORLD_QUIET_HOURS`, "22-8"), is under `KAIZEN_WORLD_MAX_PER_DAY` (2) for the operator's local day, and is at least `KAIZEN_WORLD_MIN_GAP_MINUTES` (60) after the last one. If the operator spoke in the last 10 minutes, the interjection governor's pre-send re-check (ADR 0005) must find it on topic, or it waits. Quiet hours, the limit, the gap and a busy operator defer rather than drop. A candidate that passes becomes a proposed message in `<state_dir>/world/proactive.json`, which also keeps dedup and the daily count across restarts.
- **Why one fact word is enough:** a fact word in a fresh title scores 0.7, just over the bar, so "my editor is neovim" lets a Neovim release through. A fact word only in a summary (0.42) does not. The daily limit and quiet hours are what keep this from becoming noise; if it proves too chatty, raise the bar rather than add rules.
- **Nothing is sent.** Messages are composed from a fixed template; the ADR has the cloud model compose them, which is not built. Delivery is a stub (`NullDelivery`) that nothing calls, and there is no command or endpoint yet to review the queue.
- **Scheduler:** the daemon runs a world pass every `KAIZEN_WORLD_INTERVAL_SECONDS` (900) only when world awareness is on. It points the "don't interrupt" check at the owner conversation.
- **Shared code touched:** settings in `config.py`; an optional `world` argument and one block in `ContextEngine.build`; `AgentBundle.world` and its construction in `bootstrap.py`; a `world_interval` and `world_pass` in the scheduler; two lines in `create_app`; a step hook and an import in the eval harness; the eval baseline.
- **Evals:** fourteen `world` rows, all passing in mock mode: a relevant item is proposed and an irrelevant one is not, the daily limit and gap hold across a restart, quiet hours in New York hold and release, one story from two feeds is proposed once, a busy operator defers, only the operator's facts count, a stated date shows inside its window and not before or after it, another user's dates stay out, an event reminder fires only within its lead time, and with the flag off nothing happens.
- **Not built:** real HTTP feed fetchers (timeouts, size caps, conditional GET, per-host limits), news and market-data APIs, positions as interests (Hermes stays out of this), cloud composition and its cost, delivery to Discord or the terminal, an operator review of the queue, and a learned relevance model.

## 2026-12-16: The web client, the fact check and world awareness merged

The three branches above were built apart from the same base and merged into one tree (`g6/features`). What changed when they met:

- **Fact check on the web surface:** a browser turn goes through the same loop as a terminal turn, so it is fact-checked the same way. The browser's `web`/`local` account is linked to the operator, so the facts that decide its claims are the operator's, including ones said in the terminal (eval row `factcheck-web`). A browser that is not the owner (`KAIZEN_TERMINAL_IS_OWNER=false`) has its own private conversation; its claims are checked against that speaker's own facts, the same as another user's Discord DM, so nothing needed skipping there. Server channels stay skipped.
- **"Coming up" on the web surface:** the context engine adds the block only when the speaker resolves to the operator in a private place. The linked browser does; an unlinked one does not (unit tests in `tests/test_web_client.py`).
- **A world tab in the web client:** `GET /web/api/world` lists the proactive queue, newest first, at most 50. It is read-only (no route changes the queue) and returns nothing when world awareness is off or the browser is not the owner, since the queue is built from the operator's interests. The `initiation.py` note that an operator-facing review was missing now points here; approving or dismissing an entry is still not built.
- **Scenario files:** the three new files were all named `9-*.toml`. They are now `9-web.toml`, `10-factcheck.toml` and `11-world.toml`, and the loader sorts files by their leading number, so 10 and 11 come after 9.
- **Docs:** the README describes the three features as built, with their flags and limits, and its "not built" line now lists only what is missing. `.env.example` lists the new settings. The internal track B build prompt was removed on the web client branch.
- **Review fixes:**
  - A daemon listening on loopback now checks the `Host` header on every route, reads of the plain API included, not only on the web client's paths. Before, a DNS-rebinding page could read `/proposals`, `/traits`, `/skills` and `/sessions/{id}`. The terminal and the Discord bot connect to 127.0.0.1, so they pass; tests and the eval harness now use that address too.
  - Feed titles no longer go into the "Coming up" block. Dates from feed items go in a separate system block labelled as untrusted third-party text, each title quoted on one line and capped at 80 characters. The operator's own dates stay in "Coming up".
  - The model claim extractor runs under a 5 second timeout and falls back to the patterns on a timeout or an error.
  - Stored values and attributes are put on one line before they go into a fact-check note, so a stored fact can't add lines that look like more notes.
- **Tests:** 425 (422 run, 3 skip). Evals in mock mode: 56 pass, 1 known gap, 2 skipped.
