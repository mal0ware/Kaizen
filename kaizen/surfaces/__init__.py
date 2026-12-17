"""Surfaces: thin clients of the core (ADR 0004).

Built: ``discord_bot`` (gateway plus the engagement policy) and ``web`` (a
static browser client the daemon serves at ``/`` on loopback). The runnable
dev CLI lives in ``kaizen.cli``; a richer terminal UI (Rich + prompt_toolkit)
is not built.
"""
