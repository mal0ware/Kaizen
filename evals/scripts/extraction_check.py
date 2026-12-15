"""How many simple facts does the scribe's extraction prompt catch on a local model?

A seed for the "optimise the fact-extraction prompt" milestone, not the
milestone itself: eight made-up messages, one fact each, one run, two prompts
(the scribe's current EXTRACTION_PROMPT and a plainer alternative). A fact
counts as caught if its key word appears in an extracted attribute or value.
Eight cases are too few to choose a prompt with; the real version needs a
hand-labelled set of the operator's own messages and a held-out split.

    gpuq lock --name extraction-check -- python evals/scripts/extraction_check.py qwen2.5:7b-instruct

Also reports replies the parser drops because they are not a JSON array of
objects (for example a flat ["user", "editor", "neovim"]).
"""
from __future__ import annotations

import asyncio
import json
import sys

from kaizen.core.models import Message, Role
from kaizen.memory.scribe import EXTRACTION_PROMPT, parse_facts
from kaizen.providers.base import CompletionRequest
from kaizen.providers.local import LocalProvider

CASES = [
    ("my editor is neovim", "neovim"),
    ("my dog is called Biscuit", "biscuit"),
    ("I moved to Lisbon last year", "lisbon"),
    ("I'm studying for a statistics exam next week", "statistic"),
    ("I use Blender for my animation project", "blender"),
    ("I prefer short answers", "short"),
    ("my laptop is a ThinkPad X1", "thinkpad"),
    ("I hate when you add disclaimers", "disclaimer"),
]

ALT_PROMPT = (
    "Extract durable facts about the user from the message below. Include preferences, "
    "tools they use, projects, places, pets and plans, even if stated casually. Output ONLY a "
    'JSON array of objects with keys "subject", "attribute", "value"; subject is "user". '
    "Output [] only if there is truly nothing about the user."
)


def _dropped(text: str) -> bool:
    """Model returned a JSON array, but not of objects, so parse_facts drops it."""
    try:
        data = json.loads(text.strip().strip("`").removeprefix("json").strip())
    except ValueError:
        return False
    return isinstance(data, list) and bool(data) and not any(isinstance(x, dict) for x in data)


async def score(provider: LocalProvider, prompt: str) -> tuple[int, int]:
    hits = dropped = 0
    for text, needle in CASES:
        request = CompletionRequest(
            messages=[
                Message(role=Role.SYSTEM, content=prompt),
                Message(role=Role.USER, content=f"user: {text}"),
            ],
            max_tokens=300,
        )
        reply = (await provider.complete(request)).text
        facts = parse_facts(reply)
        ok = any(needle in f"{f.attribute} {f.value}".lower() for f in facts)
        hits += ok
        dropped += _dropped(reply)
        print(f"  {'ok' if ok else 'NO'}  {text!r} -> {reply[:80]!r}")
    return hits, dropped


async def main(model: str) -> None:
    provider = LocalProvider(model)
    for name, prompt in (("current EXTRACTION_PROMPT", EXTRACTION_PROMPT), ("plainer prompt", ALT_PROMPT)):
        print(name)
        hits, dropped = await score(provider, prompt)
        print(f"  caught {hits}/{len(CASES)}; {dropped} reply(s) dropped by the parser\n")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:7b-instruct"))
