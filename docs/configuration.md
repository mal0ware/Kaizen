# Configuration

Settings are environment variables, also read from a `.env` file in the directory you start from. [`.env.example`](../.env.example) lists them.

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

## Web client

On by default (`KAIZEN_WEB_CLIENT`), and served only when the daemon listens on a loopback address (`KAIZEN_SERVICE_HOST`, default `127.0.0.1`). Its pages answer only to loopback host names, so it can't be reached from another device. The browser speaks as the terminal user: when the terminal user is the owner, the `web` account is linked to the operator before its first turn, so the browser and the terminal share one conversation and the same recalled facts. With `KAIZEN_TERMINAL_IS_OWNER=false` the browser gets a conversation of its own, and the world tab shows nothing. The page's state-changing requests need an `X-Kaizen: 1` header, and on every state-changing route, the plain API included, the daemon refuses requests a browser marks as cross-site or that carry a non-loopback `Origin`, so another site you visit can't post to it. A daemon listening on loopback also refuses any request, reads included, whose `Host` isn't `127.0.0.1`, `localhost` or `::1`, so a page that points its own domain name at your machine can't read your proposals, traits or conversations. Point `KAIZEN_SERVICE_URL` at one of those names. Approve and reject from the page go through the same approval gate as `/approve` in the terminal.

## Fact check

On by default (`KAIZEN_FACT_CHECK`). It covers claims about the person Kaizen is answering, in the forms "your X is/are/was Y" and "you are N years old", up to five per reply, and looks each one up in that person's own stored facts, never anyone else's. A conflict is not fixed before the reply goes out: the reply is sent as drafted, with a note under "Checked against what you've told me:" giving the stored value and the date it was told. A claim with nothing on record is flagged only when the reply says you told it. Nothing is checked in a server channel, where citing a private fact would leak it. `KAIZEN_FACT_CHECK_CLAIMS=model` has the local model list the claims instead of the patterns; if the model takes more than 5 seconds or fails, the patterns are used. It has not been measured on a real model yet.

## World awareness

Off by default; set `KAIZEN_WORLD_ENABLED=true`. Two things then happen:

- Dates the operator states in a private conversation (terminal, their Discord DMs, the web client) are saved, and while one is within `KAIZEN_WORLD_CONTEXT_DAYS` (default 14) a "Coming up" line lists it in their context. Other people's dates are never noted, and the line never appears in a server channel or anyone else's conversation. Dates found in relevant feed items go in a separate block that quotes each headline on one line of at most 80 characters and labels it untrusted, so a headline can't pass for an instruction.
- The daemon reads RSS and Atom files from `KAIZEN_WORLD_FEED_DIR` (a file or a folder) every `KAIZEN_WORLD_INTERVAL_SECONDS`, scores each item against `KAIZEN_WORLD_WATCHLIST` (comma separated) and the operator's own facts, and turns items that clear the bar, along with the operator's events inside `KAIZEN_WORLD_EVENT_LEAD_DAYS`, into proposed proactive messages. A proposal also has to respect a daily limit, a minimum gap, quiet hours in `KAIZEN_TIMEZONE`, and not cut into an unrelated conversation. The queue is saved under the state folder and listed in the web client's world tab.

It works offline only. Feeds come from files you put there, and nothing fetches news, prices or anything else over the network. Relevance is keyword matching (an optional local-model blend, `KAIZEN_WORLD_MODEL_RELEVANCE`, is off by default). Proposed messages are never delivered, and there is no command to approve or dismiss them yet. `.env.example` lists the other knobs.
