"""Typed configuration via pydantic-settings.

All fields have safe defaults so the mock/dev path needs no .env. Real
deployment fills in keys and infra URLs (see ADR 0006, 0007, 0008).
"""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KAIZEN_", env_file=".env", extra="ignore")

    # Models / providers
    anthropic_api_key: str | None = None
    use_claude_code_auth: bool = False
    use_local_model: bool = False  # when True, the LOCAL tier uses Ollama instead of the mock
    local_model_endpoint: str = "http://localhost:11434"  # Ollama default
    frontier_model: str = "claude-opus-4-8"
    cheap_model: str = "claude-haiku-4-5"
    local_model: str = "qwen2.5:7b"

    # Memory
    embed_model: str = "nomic-embed-text"  # Ollama embedding model (768-dim)
    vector_dim: int = 768
    enable_scribe: bool = True  # ambient learning: extract + store facts after each exchange
    # Fact-verified reasoning (kaizen.core.factcheck): before a reply goes out,
    # what it says about the speaker ("your X is Y") is checked against that
    # speaker's stored facts and cited, corrected, or marked unconfirmed.
    # Cheap (pattern matching plus one memory lookup per claim), so on by
    # default; KAIZEN_FACT_CHECK=0 turns it off. fact_check_claims = "model"
    # has the LOCAL model list the claims instead (one extra local call on
    # replies that mention the speaker); the checking itself stays in code.
    fact_check: bool = True
    fact_check_claims: str = "rules"

    # Surfaces
    discord_token: str | None = None
    active_window_seconds: int = 180  # after you address it, keep replying for this long

    # Headless core service (`python -m kaizen serve`). Surfaces probe
    # `service_url` and attach as HTTP clients when the daemon is up.
    service_host: str = "127.0.0.1"
    service_port: int = 8420
    service_url: str = "http://127.0.0.1:8420"

    # Cross-surface sessions (daemon only). The owner has one conversation
    # that follows them between surfaces: a turn from the terminal and the
    # next one from a Discord DM land in the same session. Discord user ids
    # (comma separated) that belong to the owner. The terminal user is the
    # owner unless terminal_is_owner is off. Everyone else keeps their own
    # conversation, and server channels keep one conversation per channel.
    owner_discord_ids: str = ""
    terminal_is_owner: bool = True

    # The browser client at `/` (kaizen/surfaces/web.py). Served only when the
    # daemon listens on a loopback address, and only to loopback Host names.
    web_client: bool = True

    # Infra. Empty database_url = user facts go to SQLite in state_dir
    # (memory.sqlite); set it to use self-hosted/managed Postgres + pgvector.
    database_url: str | None = None
    redis_url: str | None = None

    # Self-state persistence (traits, skills, instincts, proposals, sessions).
    # A directory of JSON files — zero infra. Empty = in-memory (test default).
    state_dir: str = "~/.kaizen/state"

    # Background cognition (daemon only; seconds, 0 disables a cadence).
    # The per-turn scribe/curator passes run regardless — these are the
    # periodic consolidation sweeps, including instinct -> skill graduation.
    scribe_interval_seconds: float = 300
    curator_interval_seconds: float = 600

    # Proposal trials (kaizen.curator.trial): before a trait proposal reaches
    # /approve, run a fixed probe set on the LOCAL model with and without it and
    # hold it back unless a programmatic scorer shows a gain. Costs about ten
    # local completions per new proposal; off by default (the mock model makes
    # the numbers meaningless). Turn on with a real local model. Note: the
    # daemon runs per-turn learning inline, so the turn that creates a new
    # proposal waits for its trial (seconds on a local GPU).
    trial_proposals: bool = False

    # Routing: a small CPU classifier (bge-small embeddings + logistic
    # regression, kaizen.orchestration.classifier) picks local vs frontier.
    # Needs the `router` extra and the model in the local cache; without them,
    # or with this off, the keyword rules decide.
    router_classifier: bool = True

    # The operator's time zone, as an IANA name ("America/New_York"), for
    # time-of-day cues such as the late-night tone hint. Empty = this machine's
    # local time (in Docker that is UTC unless TZ or this is set).
    timezone: str = ""

    # Daily cap on estimated paid-model spend (USD), counted per local day and
    # saved in state_dir/spend.json. Empty = no cap. Once reached, the router
    # answers with the free local tier and says so. Prices are USD per million
    # tokens (input, output) used for the estimate: rough defaults, set them
    # to your provider's current prices.
    daily_budget_usd: float | None = None
    cheap_price_in: float = 1.0
    cheap_price_out: float = 5.0
    frontier_price_in: float = 5.0
    frontier_price_out: float = 25.0

    # World awareness (ADR 0011, kaizen.world). Off by default. When on, dates
    # the operator states in private ("my exam is on Dec 20") are noted and
    # shown in their context while within world_context_days, and the daemon
    # reads feed files from world_feed_dir every world_interval_seconds,
    # scores them against world_watchlist (comma separated) and the
    # operator's own facts, and queues proposed proactive messages that clear
    # the bar, the daily limit, the gap and quiet hours (local "start-end"
    # hours in KAIZEN_TIMEZONE). Nothing is sent and nothing is fetched over
    # the network; see kaizen/world/feed.py for the network opt-in.
    world_enabled: bool = False
    world_interval_seconds: float = 900
    world_feed_dir: str = ""
    world_watchlist: str = ""
    world_initiation_bar: float = 0.65
    world_max_per_day: int = 2
    world_min_gap_minutes: float = 60
    world_quiet_hours: str = "22-8"
    world_context_days: int = 14
    world_event_lead_days: int = 2
    world_model_relevance: bool = False  # blend a LOCAL-model rating into the score

    # Behavior
    system_prompt: str = "You are Kaizen, a personal, always-improving assistant."
    talkativeness: float = 0.5


def load_settings() -> Settings:
    return Settings()
