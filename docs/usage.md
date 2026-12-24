# Using Kaizen

The quick start in the [README](../README.md#try-it) gets you a working terminal session on the mock model. This page covers the extras, the three ways to run it and the test commands.

## Extras

The quick start installs the `service` extra. Add others for what you want to use, for example `pip install -e ".[service,discord,anthropic]"`:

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
python -m kaizen serve             # the daemon: HTTP API and web client on 127.0.0.1:8420
python -m kaizen                   # terminal REPL, in a second terminal
python -m kaizen.surfaces.discord_bot   # Discord bot: needs the discord extra and KAIZEN_DISCORD_TOKEN
```

With no keys and no infrastructure, everything runs on the mock model, and the loop, curator, approval gate and persistence all work.

In the REPL, `/proposals`, `/approve <id>`, `/reject <id>`, `/held`, `/traits` and `/skills` manage what it has learned, and `/where` lists the surfaces the current conversation has been on. In a Discord DM the same commands start with `!`.

With the daemon running, open `http://127.0.0.1:8420/` in a browser for the web client. The same commands work in its chat box, and its tabs show the same views (plus `world`). It has no streaming: a reply appears whole when the turn ends, and turns sent from another surface show up when you reload the page.


## Tests

```bash
pip install -e ".[dev,db,local,discord,anthropic,service]"
ruff check .
mypy kaizen
pytest -q
```

CI runs these three and the mock-mode evals on every push to `master` and on pull requests.
