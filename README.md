<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" alt="Kaizen, a personal AI agent that learns how you like things and asks before it changes itself. A proposal card shows the instinct 'short answers, no preamble' at confidence 0.40 with approve and reject buttons and an approved stamp. The card is an illustration drawn from the README's mock-mode session, not a screenshot." width="100%">
</picture>

[![CI](https://github.com/mal0ware/Kaizen/actions/workflows/ci.yml/badge.svg)](https://github.com/mal0ware/Kaizen/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-b44a2e)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)](pyproject.toml)
[![Status: built, not deployed](https://img.shields.io/badge/status-built%2C%20not%20deployed-c68a1d)](docs/status.md)

[Try it](#try-it) &nbsp;·&nbsp; [How it works](#how-it-works) &nbsp;·&nbsp; [How I check it](#how-i-check-it) &nbsp;·&nbsp; [Limits](#what-it-cant-do-yet) &nbsp;·&nbsp; [Docs](#documentation)

</div>

A personal AI agent that learns your preferences and asks before it changes itself.

When you tell Kaizen how you like things, it writes a proposal. New traits and skills apply only after you approve them. Facts about you are saved to memory as you talk.

You can reach it from a terminal, Discord, or a web page it serves on your machine. It runs locally today and I haven't deployed it to a server.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/meters-dark.svg">
  <img src="assets/meters-light.svg" alt="Kaizen at a glance: 425 tests, 422 of which need no infrastructure. 55 scenario evals pass in CI with 1 known gap and 3 skipped. The routing classifier gets 45 of 49 held-out messages right against 31 for keyword rules. 14 decision records. MIT licence." width="100%">
</picture>

This is real output from mock mode, where the model just echoes you. The proposal and the approval are the real code.

```text
you> I prefer short answers, no preamble

you> /proposals
  [b348c2e1] instinct conf=0.40  short answers, no preamble
           why: Observed 1 time(s) in this session as a stated preference.

you> /approve b348c2e1
learned trait added: When relevant (answers preamble short): short answers, no preamble.
```

## Try it

You need Python 3.12 or newer. No API key and no GPU: it starts on a mock model that echoes you, and the approval flow is real.

```bash
git clone https://github.com/mal0ware/Kaizen.git
cd Kaizen
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[service]"
python -m kaizen
```

For real replies, point it at [Ollama](https://ollama.com) or the Anthropic API. The table under [Configure](#configure) shows which settings do that. To keep one memory across the terminal, Discord and the browser, run `python -m kaizen serve` and attach to it. [Using Kaizen](docs/usage.md) has the commands.

The web client, running on the mock model, after one stated preference. The proposal waits for approve or reject:

<p align="center">
  <img src="assets/web-client.png" width="760" alt="Kaizen's web client in a browser. The chat shows two messages and the mock model echoing them. Under the composer, a pending proposal reads: instinct, confidence 0.40, short answers, no preamble, why: observed 1 time in this session as a stated preference, with approve and reject buttons." />
</p>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/flow-dark.svg">
  <img src="assets/flow-light.svg" alt="Two lanes. Top lane, one turn: you write on the terminal, Discord or the web page. Likely credentials are redacted. The router picks a local, cheap or frontier model. A code check compares claims about you with stored facts. Then the reply goes out. Bottom lane, learning in the background: the scribe saves facts to memory and the curator turns stated preferences into proposals. Proposals wait in a queue until you approve them, and only then do they become traits and skills that reach the prompt." width="100%">
</picture>

The core (reasoning, memory, learned traits) has no UI of its own. It runs as a daemon, and the terminal REPL, the Discord bot and the web client attach to it over HTTP. They share one memory, one set of traits and one approval queue. Each also runs on its own when no daemon is up.

Each message goes to one of three tiers: a local model through Ollama, a cheap Anthropic model, or a frontier model. A small classifier on the CPU decides (keyword rules do it when the `router` extra is not installed), and a daily spend cap can keep it on the local tier. Likely credentials are redacted before a message is stored or sent to a model.

Before a reply goes out, what it says about you ("your favourite colour is blue") is checked against what you have told Kaizen. A matching claim gets a note citing when you said it, and a contradicting one gets a note with what you actually said. Code does the checking, so the model never grades its own reply.

A scribe pulls facts out of your messages and a curator turns stated preferences into proposals that wait for `/approve`. With world awareness turned on, dates you mention ("my exam is on Dec 20") show up in your context as they get close, and the daemon queues proactive messages about feed items that match your interests. It never sends them. [How it works](docs/how-it-works.md) walks through a turn step by step.

## How I check it

Unit tests check functions. The scenario evals play short conversations against the same agent the CLI builds, then read its state afterwards: approved traits, pending proposals, which tier answered, what reached the prompt.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/evals-dark.svg">
  <img src="assets/evals-light.svg" alt="The 59 mock-mode scenario evals of 2026-12-23 in twelve groups. 55 pass, 1 is a known gap in routing and 3 are skipped. Approval gate 6, routing 4, memory 5, tools 2, persona 3, learning 5, budget 1, identity 3, sessions 5, web client 2, fact check 5, world awareness 14." width="100%">
</picture>

- 425 tests. 422 need no infrastructure and run in CI.
- CI passes 55 scenario evals in mock mode, with 1 known gap listed.
- Message routing uses a small CPU classifier. It got 45 of 49 held-out messages right, against 31 for keyword rules.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/results-dark.svg">
  <img src="assets/results-light.svg" alt="Three panels. Routing: on 49 held-out messages the CPU classifier is right on 45 and keyword rules on 31. Fact extraction on qwen2.5:7b-instruct over 96 made-up messages: the current prompt catches 36 percent of facts, a plain prompt 72, a prompt with examples 97 with 16 false positives in 48 runs, and a strict prompt 91 with 1. Measured proposals: a trait scored 0.50 before and 0.90 to 0.94 after on 5 probes." width="100%">
</picture>

Known weak spot: on qwen2.5:7b-instruct, the current extraction prompt misses most plain facts. A plainer prompt does better on made-up messages, but real ones are harder, so the scribe keeps its prompt until I have checked labels to choose with. [Evals](docs/evals.md) has the tables, the commands and the result files.

## What it can't do yet

- It is not deployed. The [deploy kit](deploy/) and [runbook](deploy/runbook.md) for a DigitalOcean Droplet have not been run on a real server.
- Parts have not run against the real thing: the Anthropic API provider, the Ollama embedder, the Discord bot, and the web client on a real model. The screenshot above is the page in a headless browser on the mock model, and its tests drive the routes and read the page and script as text.
- The fact check and world awareness have not been tried on a real local model.
- Memory recall on qwen2.5:7b-instruct failed 0 of 3 runs on 2026-12-15, because of the extraction prompt above.
- World awareness works offline. Feeds come from files you put there, nothing fetches news over the network, and proposed messages are never delivered.
- The model's tools today are the current time and an echo. Web search, financial data and document tools are designed, not built.
- Cross-surface conversations need the daemon. Embedded processes each keep their own.

[Status](docs/status.md) lists what has been checked against real services and what is designed but not built.

## Configure

Settings are environment variables, also read from a `.env` file in the directory you start from. [`.env.example`](.env.example) lists them.

| To use | Set |
|---|---|
| A local model | `KAIZEN_USE_LOCAL_MODEL=true`, with [Ollama](https://ollama.com) running and `KAIZEN_LOCAL_MODEL` pulled (default `qwen2.5:7b`) |
| The Anthropic API | `KAIZEN_ANTHROPIC_API_KEY`, plus the `anthropic` extra |
| Claude Code for the frontier tier | `KAIZEN_USE_CLAUDE_CODE_AUTH=true`, with the `claude` command installed and signed in |
| The CPU routing classifier | the `router` extra, then `python -m kaizen.orchestration.classifier --fetch` once (130 MB download) |
| A daily spend cap | `KAIZEN_DAILY_BUDGET_USD` |

Set up the local model as well as a paid one. Without it, the local tier is still the mock, so short messages get an echo back. State is stored as JSON under `KAIZEN_STATE_DIR` (default `~/.kaizen/state`), and facts go to SQLite in the same folder unless you set `KAIZEN_DATABASE_URL` for Postgres with `pgvector`. [Configuration](docs/configuration.md) covers the rest: the owner and identity settings, the web client's protections, the fact check and world awareness.

## Stack

- Python 3.12 or newer. [ADR 0001](docs/decisions/0001-language-and-performance.md) allows Rust or C++ for hot paths once profiling calls for it. There is none yet.
- SQLite by default, or Postgres with `pgvector`. Redis is configured but nothing uses it yet.
- `discord.py`, a plain terminal REPL, a FastAPI service with `httpx` clients, and a web page in plain HTML, CSS and JavaScript with no build step.
- About 9,700 lines of Python in `kaizen/`.

## Documentation

| Page | What is in it |
|---|---|
| [How it works](docs/how-it-works.md) | The daemon, one turn from message to reply, and how proposals are learned and approved |
| [Using Kaizen](docs/usage.md) | Extras, the three ways to run it and the test commands |
| [Configuration](docs/configuration.md) | Environment variables, the web client, the fact check and world awareness |
| [Evals](docs/evals.md) | Scenario evals by group, the routing classifier, fact extraction and measured proposals |
| [Status](docs/status.md) | What is built, what has run for real and what is only designed |
| [Architecture](docs/architecture.md) | The system design, including parts not built yet |
| [Decisions](docs/decisions/) | Settled choices, one per file |
| [Design log](docs/design-log.md) | Every decision, what changed and why |
| [Trust model](docs/security/trust-model.md) | What the approval gate covers |

The [documentation index](docs/README.md) lists the rest.

## License

Kaizen is a clean reimplementation inspired by existing agent harnesses, and no third-party code is copied. [MIT](LICENSE).
