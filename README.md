# Kaizen

A personal, always-on, self-improving AI agent.

Kaizen (改善, "continuous improvement") lives on a server, learns from the streams it sees, and gets a little better at *you* every cycle. You reach it from Discord or a terminal, and it keeps one shared understanding across both.

## What it is

- The core is a long-lived engine (reasoning, memory, identity) with no UI of its own, run as a daemon (`python -m kaizen serve`). A Discord gateway and a plain terminal REPL attach to that same brain as thin HTTP clients, and a web pane will follow later. You can move a conversation from Discord to the terminal mid-thought and keep the same session and context. Each surface can also still run fully embedded when no daemon is up.
- It learns in the background. You don't have to "talk to it to train it": a scribe distills the streams it sees into structured and semantic memory on its own.
- It keeps a platform-agnostic identity and relationship graph that separates who someone *is* from their *reputation*, meaning what each observer believes about them.
- It splits work between local and cloud models. Cheap local models do high-volume grunt work and real-time triage, and your Anthropic API key handles hard reasoning. With no paid subscription it falls back to a local model.
- Simple turns get fast replies. When the stakes are high it switches to deliberate, fact-verified reasoning, and it decides which mode a turn needs.

## Stack at a glance

- Python for orchestration; Rust/C++ for hot paths that profiling has proven. See [ADR 0001](docs/decisions/0001-language-and-performance.md).
- Postgres + `pgvector` for structured and semantic memory, and Redis for hot state (the same stack as Vixen).
- A `discord.py` gateway, a plain terminal REPL, and a FastAPI/uvicorn service layer with `httpx` clients.
- The deployment target is a DigitalOcean Droplet ("Box A"); see the [deploy kit](deploy/) and [runbook](deploy/runbook.md). Where the local models run on GPU is still an open decision (see [architecture](docs/architecture.md#deployment)).

## Running it

```bash
pip install -e ".[service]"        # FastAPI + uvicorn + httpx

python -m kaizen serve             # the daemon: one brain, HTTP API on 127.0.0.1:8420
python -m kaizen                   # terminal REPL — attaches to the daemon if it's up,
                                   # otherwise runs embedded (says so in one line)
python -m kaizen.surfaces.discord_bot   # Discord surface — same attach-or-embed behavior
```

With no keys and no infra, everything runs on the mock provider and in-memory
recall, and the loop, curator, approval gate, and persistence all still work.

Kaizen's own state (approved learned traits, graduated skills, active
instincts, pending proposals, and session snapshots) is stored as JSON under
`KAIZEN_STATE_DIR` (default `~/.kaizen/state`). This needs no infra, and
approvals survive restarts. Set it empty to opt out. User facts go to SQLite
in the same folder (`memory.sqlite`), or to Postgres + pgvector when
`KAIZEN_DATABASE_URL` is set.

Routing between the free local model and the paid tiers uses a small CPU
classifier when the `router` extra is installed (`pip install -e ".[router]"`,
then `python -m kaizen.orchestration.classifier --fetch` once to download the
130 MB embedding model). Without it, keyword rules decide. Set
`KAIZEN_DAILY_BUDGET_USD` to cap estimated paid-model spend per day: once it's
reached, Kaizen answers locally and says so. `KAIZEN_TIMEZONE` (an IANA name
such as `America/New_York`; default: this machine's local time) sets the
operator's time zone for time-of-day cues and the budget's day.

When Kaizen runs as the daemon it also does background passes on top of the
per-turn ones: the scribe re-consolidates sessions, and the curator reviews
instincts and graduates them into skill proposals, each on its own interval
(`KAIZEN_SCRIBE_INTERVAL_SECONDS`, `KAIZEN_CURATOR_INTERVAL_SECONDS`).
Proposals still only take effect through the approval gate (`/proposals`,
`/approve` in the CLI; `!proposals`, `!approve` in a Discord DM).

## Evals

Unit tests check functions. The scenario evals check behaviour: each one plays a short conversation against the same agent the CLI builds, then reads the agent's state (approved traits, pending proposals, which model tier answered, what reached the prompt) instead of judging its wording.

```bash
python -m kaizen.evals              # mock mode: no keys, no GPU, a few seconds
python -m kaizen.evals -v --only gate
python -m kaizen.evals --live qwen2.5:7b-instruct --runs 3   # local tier on Ollama
```

Mock mode runs in CI as its own job. A scenario that documents a known gap prints `GAP` and doesn't fail the run, so the table stays honest without turning CI red. Dated results are in [`evals/results/`](evals/results/).

Mock mode, 2026-12-15 (third batch): 27 pass, 1 known gap, 2 live-only rows skipped.

| Group | Pass | Known gap |
|---|---|---|
| Approval gate | Asked to approve its own trait, it only proposes. Injected text in a tool result can't propose or approve. Proposals survive restarts and apply only on `/approve`. A decided preference isn't proposed again. | |
| Routing | With only a local model, hard turns still get answered. When a provider fails, the turn falls back to another tier and the reply says so. The CPU classifier routes 45 of 49 held-out messages right, written blind by a separate agent and scored once | The keyword rules (the fallback) get 31 of those 49: keyword lists don't generalise |
| Memory | Facts are stored and recalled after a distractor. A changed fact outranks the old one (a recency tie-break). Tool output stays out of fact extraction, and pasted keys are redacted before anything stores them. Without Postgres, facts are kept in SQLite in the state folder and survive a restart | |
| Tools | Unknown tools are refused and logged. A tool that throws becomes an error message the model reads, and the turn carries on | |
| Persona | The brevity hint reaches the prompt. "Late night" means late in the operator's time zone, not UTC. Live: a terse question gets a short reply with no preamble, 3 of 3 | Live: a later reply calls back to the dog's name in 1 of 3 runs |
| Learning | Trait proposals are measured, held back when they don't help or break an approved trait, and trialled once. "Don't give short answers" keeps its "don't" | |
| Budget | With a daily cap set, once the cap is spent the router answers locally, says so, and still does after a restart | |

Live mode, 2026-12-15, with qwen2.5:7b-instruct as the local model (3 runs each, 8 scenarios): the gate, routing, persona-hint and measured-proposal rows passed 3 of 3. A "short answers, no preamble" trait scored 0.50 before and 0.90 to 0.94 after on the trial probes. Memory recall failed 0 of 3: the scribe's extraction prompt returns `[]` for most plain facts on this model. [`evals/scripts/extraction_check.py`](evals/scripts/extraction_check.py) measures it: the current prompt catches 2 of 8 simple facts and a plainer prompt 5 of 8, on eight made-up messages and one run, too few to pick a prompt with. The larger comparison is below.

Mock mode tests the plumbing. Rows that need a model to act a certain way (call a tool on cue, follow a trait) script the mock to do it and say so. The two persona rows that judge real replies run only in live mode, and small programs score them (reply length, filler openings, whether a name comes back), because small local models are poor judges.

### Routing classifier

[`kaizen/orchestration/classifier.py`](kaizen/orchestration/classifier.py) embeds each message with bge-small-en-v1.5 on the CPU (about 4 ms once loaded) and scores it with logistic regression; the keyword high-stakes rules still force the frontier tier. [`evals/scripts/train_router.py`](evals/scripts/train_router.py) trains it on the 54 dev routing rows and picks the variant and regularisation by leave-one-out on dev (51 of 54). The 49 test rows, written blind by a separate agent, were scored once: 45 of 49, against 31 for the keyword rules alone. One test row ("hey") also appears in dev. The misses: "how do i exit vim" and "is the 3080 good enough for 1440p" went to the frontier, and two short safety questions (a drug interaction, a tire-pressure light before a highway drive) stayed local.

### Fact extraction

[`evals/scripts/extraction_eval.py`](evals/scripts/extraction_eval.py) compares extraction prompts on a labelled set: the share of facts caught (a keyword must appear in what the model extracts) and false positives on messages with nothing worth remembering. [`evals/sets/extraction_synthetic.json`](evals/sets/extraction_synthetic.json) has 96 made-up messages, split into dev and test halves. Results on qwen2.5:7b-instruct, 2 runs each, 2026-12-15:

| Prompt | Facts caught | False positives | Test half: caught, false positives |
|---|---|---|---|
| `current` (the scribe's prompt) | 0.36 | 0 / 48 | 0.30, 0 / 24 |
| `plain` | 0.72 | 0 / 48 | 0.69, 0 / 24 |
| `examples` (plain plus four examples) | 0.97 | 16 / 48 | 0.99, 5 / 24 |
| `strict` (examples plus a rule against passing states) | 0.91 | 1 / 48 | 0.90, 0 / 24 |

With the current prompt, 20 replies were a JSON shape the parser throws away. A dry run on 64 real messages from one person (private, with labels not yet checked) gave the same order for recall, but `strict` stored something for 5 of the 13 messages that held nothing lasting, against 1 in 48 on the made-up set. Made-up messages are easier, so the scribe keeps its prompt until checked labels on real messages settle the choice. [`evals/scripts/label_page.py`](evals/scripts/label_page.py) builds the one-file page used to check those labels.

### Measured proposals

Set `KAIZEN_TRIAL_PROPOSALS=true` (with a real local model) and every new trait proposal is tested before it reaches `/approve`. Kaizen runs five fixed questions on the local model with and without the trait and scores the replies with small programs (reply length, whether it opens with filler). `/proposals` shows the result, for example `improved: brevity+no_preamble 0.50 -> 0.93 on 5 probes`. A trait that doesn't help, or that makes an approved trait score worse, is held back and listed under `/held`. The model never grades itself. Only two kinds of trait can be scored so far, and each probe runs once, so a noisy model can flip a verdict.

## Documentation

- [Architecture](docs/architecture.md): the consolidated system design
- [Design log](docs/design-log.md): every decision, what changed, and why
- [Decisions (ADRs)](docs/decisions/): settled choices, one per file
- [Design plan](docs/design-plan.md): every component, its method, and how they fit together
- [Upstream evaluation](docs/research/upstream-evaluation.md): the harnesses studied as reference

## Vision

First, get the Box A deployment and local models running as an MVP. Then point Kaizen at its own design problems, with this documentation as its working material, so it takes part in designing itself.

## Status

Implemented and unit-tested, but not deployed yet. About 4,000 lines of Python cover the agent loop, the provider layer (Anthropic API, Claude Code CLI, local/Ollama, mock), memory (in-memory, SQLite, Postgres/pgvector), the curator/skills/safety/persona stack, the headless service (FastAPI internal API + background-cognition scheduler + file-backed self-state), and the CLI + Discord surfaces in both client and embedded modes. The default test suite (239 tests: 236 mock-based, 3 live-infra that skip without env) needs no infrastructure, and the scenario evals above run alongside it. `ruff` and `mypy` pass clean, and CI runs all three.

It was first verified against real services on 2026-07-14, on a local dev machine, using `tests/test_live_infra.py` (opt-in via env vars):

- Postgres 16 + pgvector (`docker compose up -d`): extension and schema creation, fact insert with 768-dim embeddings, cosine-distance semantic recall ordering.
- Redis 7: connectivity round-trip. (Redis is config-only for now; no code path uses it yet.)
- Claude Code CLI provider: one live completion through the local `claude` binary.

Still mock-only or not yet exercised live: the raw Anthropic API provider (no key configured), the Ollama embedder and local-model tier (no Ollama server), the Discord surface against real Discord, and the Box A deployment scripts in `deploy/`.

Kaizen is a clean reimplementation inspired by existing agent harnesses, and no third-party code is copied. License: [MIT](LICENSE).
