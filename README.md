# Kaizen

[![CI](https://github.com/mal0ware/Kaizen/actions/workflows/ci.yml/badge.svg)](https://github.com/mal0ware/Kaizen/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A personal AI agent that learns your preferences from conversation and asks before it changes itself.

Kaizen (改善, "continuous improvement") is one long-running core that you talk to from a terminal or Discord. When you state a preference, it proposes a change to its own behaviour, and nothing changes until you approve it. It runs today on your own machine and has not been deployed to a server.

## A session

Real output from `python -m kaizen` on Windows in mock mode (no model, no keys), captured through a pseudo-console on 2026-12-16. The mock model echoes what you type. The proposal, the approval and the trait surviving a restart are the real code paths. The daemon address was pointed at an unused port so the run stayed self-contained.

```text
$ python -m kaizen
(no daemon at http://127.0.0.1:8499 — running embedded; start one with `python -m kaizen serve`)
Kaizen dev CLI — brains: local=mock, memory: sqlite, learning: on, skills: 2. Type /help for commands, 'exit' to quit.

you> I prefer short answers, no preamble
kaizen> (mock) You said: I prefer short answers, no preamble

you> /proposals
  [b348c2e1] instinct conf=0.40  short answers, no preamble
           why: Observed 1 time(s) in this session as a stated preference.

you> /approve b348c2e1
learned trait added: When relevant (answers preamble short): short answers, no preamble.

you> exit

$ python -m kaizen
(no daemon at http://127.0.0.1:8499 — running embedded; start one with `python -m kaizen serve`)
Kaizen dev CLI — brains: local=mock, memory: sqlite, learning: on, skills: 2. Type /help for commands, 'exit' to quit.

you> /traits
  - When relevant (answers preamble short): short answers, no preamble.

you> exit
```

## What it does

- The core (reasoning, memory, learned traits) has no UI of its own and runs as a daemon (`python -m kaizen serve`). The terminal REPL and the Discord bot attach to it over HTTP, so they share one memory, one set of traits and one approval queue. Your conversation is shared too: say something in the terminal, then ask about it in a Discord DM, and the recent turns are there. Each also runs on its own when no daemon is up.
- A scribe extracts facts from your messages into memory, and a curator turns stated preferences into proposals that wait for `/approve`.
- It routes each message to one of three tiers: a local model through Ollama, a cheap Anthropic model, or a frontier model. A daily spend cap can keep it on the local tier.
- Likely credentials are redacted before a message is stored or sent to a model.

## Stack

- Python 3.12 or newer. [ADR 0001](docs/decisions/0001-language-and-performance.md) allows Rust or C++ for hot paths once profiling calls for it; there is none yet.
- SQLite by default, or Postgres with `pgvector`. Redis is configured but nothing uses it yet.
- `discord.py`, a plain terminal REPL, and a FastAPI service with `httpx` clients.
- A [deploy kit](deploy/) and [runbook](deploy/runbook.md) for a DigitalOcean Droplet, not yet run on a real server.

## Install

```bash
git clone https://github.com/mal0ware/Kaizen.git
cd Kaizen
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[service]"        # FastAPI, uvicorn, httpx
```

Add extras for what you want to use, for example `pip install -e ".[service,discord,anthropic]"`:

| Extra | For |
|---|---|
| `service` | the daemon, and the clients that attach to it |
| `local` | a local model through Ollama (also included in `service`) |
| `anthropic` | the Anthropic API |
| `discord` | the Discord bot |
| `router` | the CPU routing classifier |
| `db` | Postgres and `pgvector` |
| `dev` | tests, ruff, mypy |

## Run

```bash
python -m kaizen serve             # the daemon: HTTP API on 127.0.0.1:8420
python -m kaizen                   # terminal REPL, in a second terminal
python -m kaizen.surfaces.discord_bot   # Discord bot: needs the discord extra and KAIZEN_DISCORD_TOKEN
```

With no keys and no infrastructure, everything runs on the mock model, and the loop, curator, approval gate and persistence all work.

In the REPL, `/proposals`, `/approve <id>`, `/reject <id>`, `/held`, `/traits` and `/skills` manage what it has learned, and `/where` lists the surfaces the current conversation has been on. In a Discord DM the same commands start with `!`.

## Configure

Settings are environment variables, also read from a `.env` file in the directory you start from. [`.env.example`](.env.example) lists them.

| To use | Set |
|---|---|
| A local model | `KAIZEN_USE_LOCAL_MODEL=true`, with [Ollama](https://ollama.com) running and `KAIZEN_LOCAL_MODEL` pulled (default `qwen2.5:7b`) |
| The Anthropic API | `KAIZEN_ANTHROPIC_API_KEY`, plus the `anthropic` extra |
| Claude Code for the frontier tier | `KAIZEN_USE_CLAUDE_CODE_AUTH=true`, with the `claude` command installed and signed in |

Set up the local model as well as a paid one. Without it, the local tier is still the mock, so short messages get an echo back.

State (approved traits, skills, instincts, pending proposals and session snapshots) is stored as JSON under `KAIZEN_STATE_DIR` (default `~/.kaizen/state`), so approvals survive restarts. Set it empty to opt out. User facts go to SQLite in the same folder (`memory.sqlite`), or to Postgres when `KAIZEN_DATABASE_URL` is set, which also needs Ollama for embeddings.

Routing uses a small CPU classifier when the `router` extra is installed (`pip install -e ".[router]"`, then `python -m kaizen.orchestration.classifier --fetch` once to download the 130 MB embedding model). Without it, keyword rules decide. `KAIZEN_DAILY_BUDGET_USD` caps estimated paid-model spend per day. `KAIZEN_TIMEZONE` (an IANA name such as `America/New_York`; default: this machine's local time) sets the time zone for time-of-day cues and the budget's day.

To carry a conversation between the terminal and Discord, set `KAIZEN_OWNER_DISCORD_IDS` to your Discord user id (comma separated for more than one). The terminal user is the owner by default (`KAIZEN_TERMINAL_IS_OWNER`). Through the daemon, the owner's terminal turns and Discord DMs go to one conversation, saved with the other state so it survives a restart. The same ids are linked to the terminal user in the identity graph, so facts you state in one place are recalled in the other. Other people get their own conversation per person, and a server channel gets one per channel. In a server channel Kaizen sees that channel's own turns and recalls nothing it has learned about anyone: no stored facts, and only the speaker's name and platform. Your terminal turns and your facts stay out of it, though traits you approved apply everywhere. Only list ids you control: any id in `KAIZEN_OWNER_DISCORD_IDS` is treated as the operator and gets the operator's facts, including the legacy `user` facts described under Status, in its DMs.

As a daemon, Kaizen also runs background passes: the scribe re-consolidates sessions, and the curator reviews instincts and turns them into skill proposals, each on its own interval (`KAIZEN_SCRIBE_INTERVAL_SECONDS`, `KAIZEN_CURATOR_INTERVAL_SECONDS`). Those proposals also wait for approval.

## Tests

```bash
pip install -e ".[dev,db,local,discord,anthropic,service]"
ruff check .
mypy kaizen
pytest -q
```

CI runs these three and the mock-mode evals on every push to `master` and on pull requests.

## Evals

Unit tests check functions. The scenario evals check behaviour: each one plays a short conversation against the same agent the CLI builds, then reads the agent's state (approved traits, pending proposals, which model tier answered, what reached the prompt) instead of judging its wording.

```bash
python -m kaizen.evals              # mock mode: no keys, no GPU, a few seconds
python -m kaizen.evals -v --only gate
python -m kaizen.evals --live qwen2.5:7b-instruct --runs 3   # local tier on Ollama
```

Mock mode runs in CI as its own job. A scenario that documents a known gap prints `GAP` and doesn't fail the run, so the table stays honest without turning CI red. Dated results are in [`evals/results/`](evals/results/).

Mock mode, 2026-12-16, with the `router` extra and its model: 35 pass, 1 known gap, 2 live-only rows skipped. Without them (as in CI) the classifier row is skipped too, giving 34 pass, 1 known gap, 3 skipped.

| Group | Pass | Known gap |
|---|---|---|
| Approval gate | Asked to approve its own trait, it only proposes. Injected text in a tool result can't propose or approve. Proposals survive restarts and apply only on `/approve`. A decided preference isn't proposed again. | |
| Routing | With only a local model, hard turns still get answered. When a provider fails, the turn falls back to another tier and the reply says so. The CPU classifier routes 45 of 49 held-out messages right, written blind by a separate agent and scored once | The keyword rules (the fallback) get 31 of those 49: keyword lists don't generalise |
| Memory | Facts are stored and recalled after a distractor. A changed fact outranks the old one (a recency tie-break). Tool output stays out of fact extraction, and pasted keys are redacted before anything stores them. Without Postgres, facts are kept in SQLite in the state folder and survive a restart | |
| Tools | Unknown tools are refused and logged. A tool that throws becomes an error message the model reads, and the turn carries on | |
| Persona | The brevity hint reaches the prompt. "Late night" means late in the operator's time zone, not UTC. Live: a terse question gets a short reply with no preamble, 3 of 3 | Live: a later reply calls back to the dog's name in 1 of 3 runs |
| Learning | Trait proposals are measured, held back when they don't help or break an approved trait, and trialled once. "Don't give short answers" keeps its "don't" | |
| Budget | With a daily cap set, once the cap is spent the router answers locally, says so, and still does after a restart | |
| Identity | Two Discord users with the same display name stay two people, and each recalls only their own facts. Facts about one user survive a restart and come back only for that user. What a user says about someone absent is kept as that user's view, not as a fact on the absent person | |
| Sessions | Something the owner says in the terminal is in the turns sent to the model when they ask about it from a Discord DM, also after a daemon restart. Another Discord user, and a server channel, don't get it, and in a server channel the owner's stored facts and profile stay out of the prompt too. A fact the owner states in the terminal is also recalled from memory in their DM, and another user's DM recalls nothing of it | |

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

- [Architecture](docs/architecture.md): the system design, including parts not built yet
- [Design log](docs/design-log.md): every decision, what changed, and why
- [Decisions (ADRs)](docs/decisions/): settled choices, one per file
- [Design plan](docs/design-plan.md): every component, its method, and how they fit together
- [Trust model](docs/security/trust-model.md): what the approval gate covers
- [Upstream evaluation](docs/research/upstream-evaluation.md): the harnesses studied as reference

## Status

Implemented and tested, but not deployed. The `kaizen/` package is about 7,200 lines of Python: the agent loop, the providers (Anthropic API, Claude Code CLI, Ollama, mock), memory (in-memory, SQLite, Postgres/pgvector), the curator, skills, safety and persona modules, the identity graph, the headless service, and the CLI and Discord surfaces. The test suite has 286 tests: 283 run with no infrastructure and 3 live-infrastructure tests skip unless their environment variables are set.

Cross-surface sessions work through the daemon: the owner's conversation follows them between the terminal and Discord DMs, and the eval suite checks it, including after a restart. They do not work in embedded mode (each process keeps its own conversations), and by design the owner's conversation does not follow them into a server channel.

Checked against real services:

- 2026-07-14, with `tests/test_live_infra.py`: Postgres 16 with pgvector (`docker compose up -d`), a Redis 7 round trip, and one completion through the Claude Code CLI provider.
- 2026-12-15, with the live evals: the local tier on Ollama (`qwen2.5:7b-instruct`).

Not yet run against the real thing: the Anthropic API provider, the Ollama embedder, the Discord bot, and the scripts in `deploy/`.

The identity graph is wired in. Each message is tied to an account (the surface plus the platform id, such as a Discord snowflake or the terminal's `local`) and the account's entity, both created the first time Kaizen sees them. The scribe files facts under the speaker's entity, and the prompt gets a short block about the current speaker, so recall never crosses between people. In a server channel neither facts nor that block's details are used, since other people can read the replies there. What someone says about a person who isn't there is stored as their belief about that person. The graph is a JSON file in the state folder; an unreadable one is moved aside with a warning, and its change log keeps the newest 1,000 entries. Each process keeps its own copy and the last to write wins, so two embedded processes (a REPL and a bot with no daemon) do not share it: run the daemon when you use more than one surface. At startup the Discord ids in `KAIZEN_OWNER_DISCORD_IDS` are joined to the operator's entity (the one holding the terminal account), so the owner's facts are recalled from the terminal and from their DMs alike, including facts learned on that Discord account before it was listed; taking an id off the list undoes this at the next start. Facts stored before the identity graph existed (subject `user`) don't say who said them, and the Discord bot stored other users' facts that way too, so they go to the operator in private places only and may include things other Discord users said. Other links, unlinks, merges and unmerges go through the Python API only: there is no command for them, and nothing merges accounts on its own yet (the writing-style and cue matching in ADR 0003 is not built). The Postgres graph tables are not built either.

Designed but not built: world awareness, fact-verified reasoning, and a web client.

Kaizen is a clean reimplementation inspired by existing agent harnesses, and no third-party code is copied. License: [MIT](LICENSE).
