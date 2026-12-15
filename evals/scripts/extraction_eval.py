"""Compare fact-extraction prompts on a labelled set of messages.

    gpuq lock --name extraction-eval --priority background -- \
        python evals/scripts/extraction_eval.py evals/sets/extraction_synthetic.json \
        --model qwen2.5:7b-instruct --runs 2 --json out.json

A set is a JSON list of cases: {"id", "text", "facts": [{"fact", "needles"}],
"verdict", "split"?}. A fact counts as caught when one of its needles appears,
as a whole word, in an extracted attribute or value. A case with no facts is a
negative: extracting anything from it is a false positive.

Cases whose verdict is "right" or "fixed" are used. "wrong" and "skip" are left
out. Unreviewed cases (empty verdict) are left out unless --include-unreviewed,
which is how the pre-filled guesses can be dry-run before anyone checks them.

Each reply is scored twice: with the scribe's parse_facts, and with a lenient
parser that also accepts {"facts": [...]} and flat arrays of strings, so a
parser fix can be measured from the same replies.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from kaizen.core.models import Message, Role
from kaizen.memory.base import Fact
from kaizen.memory.scribe import EXTRACTION_PROMPT, parse_facts
from kaizen.providers.base import CompletionRequest

PLAIN_PROMPT = (
    "Extract durable facts about the user from the message below. Include preferences, "
    "tools they use, projects, places, pets and plans, even if stated casually. Output ONLY a "
    'JSON array of objects with keys "subject", "attribute", "value"; subject is "user". '
    "Output [] only if there is truly nothing about the user."
)

# Examples are made up and share no wording with any eval set.
EXAMPLES_PROMPT = PLAIN_PROMPT + (
    "\n\nExamples:\n"
    'user: i mostly code in go these days\n[{"subject": "user", "attribute": "main language", "value": "Go"}]\n'
    'user: i don\'t eat pork\n[{"subject": "user", "attribute": "diet", "value": "doesn\'t eat pork"}]\n'
    "user: what's the weather like\n[]\n"
    "user: brb, dinner\n[]"
)

# The few-shot prompt plus a rule and examples against passing states (moods,
# today's plans, requests), which it otherwise stores as facts.
STRICT_PROMPT = PLAIN_PROMPT + (
    " Skip passing states: how they feel right now, what they are about to do today, "
    "and requests or questions to you."
    "\n\nExamples:\n"
    'user: i mostly code in go these days\n[{"subject": "user", "attribute": "main language", "value": "Go"}]\n'
    'user: i don\'t eat pork\n[{"subject": "user", "attribute": "diet", "value": "doesn\'t eat pork"}]\n'
    "user: what's the weather like\n[]\n"
    "user: brb, dinner\n[]\n"
    "user: ugh i'm so sleepy rn\n[]\n"
    "user: dentist at 3 today\n[]\n"
    "user: rewrite that paragraph please\n[]"
)

PROMPTS = {"current": EXTRACTION_PROMPT, "plain": PLAIN_PROMPT, "examples": EXAMPLES_PROMPT,
           "strict": STRICT_PROMPT}


def parse_lenient(text: str) -> list[Fact]:
    """parse_facts, plus {"facts": [...]} objects and flat arrays of strings."""
    facts = parse_facts(text)
    if facts:
        return facts
    cleaned = text.strip().strip("`").removeprefix("json").strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        return []
    if isinstance(data, dict):
        inner = data.get("facts")
        return parse_facts(json.dumps(inner)) if isinstance(inner, list) else []
    if isinstance(data, list):
        values = [str(x).strip() for x in data if isinstance(x, (str, int, float)) and str(x).strip()]
        values = [v for v in values if v.lower() != "user"]
        if values:
            return [Fact(subject="user", attribute="", value=" ".join(values), source="scribe")]
    return []


def caught(needles: list[str], facts: list[Fact]) -> bool:
    # One fact per line: a multi-word needle must match inside a single fact.
    hay = "\n".join(f"{f.attribute} {f.value}" for f in facts).lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", hay) for n in needles)


def usable(case: dict, include_unreviewed: bool) -> bool:
    verdict = case.get("verdict", "")
    if verdict in ("right", "fixed"):
        return all(f.get("needles") for f in case["facts"])
    return include_unreviewed and verdict == ""


@dataclass
class Score:
    facts: int = 0
    caught: int = 0
    caught_lenient: int = 0
    negatives: int = 0
    false_pos: int = 0
    dropped: int = 0
    seconds: float = 0.0
    calls: int = 0
    misses: list[str] = field(default_factory=list)

    def add(self, case: dict, reply: str, seconds: float) -> None:
        strict, lenient = parse_facts(reply), parse_lenient(reply)
        self.seconds += seconds
        self.calls += 1
        if len(lenient) > len(strict):
            self.dropped += 1
        if not case["facts"]:
            self.negatives += 1
            self.false_pos += bool(strict)
            return
        for fact in case["facts"]:
            self.facts += 1
            hit = caught(fact["needles"], strict)
            self.caught += hit
            self.caught_lenient += caught(fact["needles"], lenient)
            if not hit:
                self.misses.append(f"{case['id']}: {fact['fact']}")

    def summary(self) -> dict:
        return {
            "fact_recall": round(self.caught / self.facts, 3) if self.facts else None,
            "fact_recall_lenient": round(self.caught_lenient / self.facts, 3) if self.facts else None,
            "false_pos_rate": round(self.false_pos / self.negatives, 3) if self.negatives else None,
            "facts": self.facts, "caught": self.caught, "caught_lenient": self.caught_lenient,
            "negatives": self.negatives, "false_pos": self.false_pos, "dropped_replies": self.dropped,
            "mean_seconds": round(self.seconds / self.calls, 2) if self.calls else None,
            "misses": self.misses,
        }


async def run(cases: list[dict], prompt: str, provider, runs: int) -> dict:
    by_split: dict[str, Score] = {"all": Score()}
    for _ in range(runs):
        for case in cases:
            request = CompletionRequest(
                messages=[Message(role=Role.SYSTEM, content=prompt),
                          Message(role=Role.USER, content=f"user: {case['text']}")],
                max_tokens=300,
            )
            start = time.perf_counter()
            reply = (await provider.complete(request)).text
            took = time.perf_counter() - start
            by_split["all"].add(case, reply, took)
            if case.get("split"):
                by_split.setdefault(case["split"], Score()).add(case, reply, took)
    return {split: score.summary() for split, score in by_split.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("--model", default="qwen2.5:7b-instruct")
    ap.add_argument("--prompts", default=",".join(PROMPTS),
                    help=f"comma-separated, from: {', '.join(PROMPTS)}")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--include-unreviewed", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    unknown = set(args.prompts.split(",")) - set(PROMPTS)
    if unknown:
        ap.error(f"unknown prompt(s): {', '.join(sorted(unknown))}")

    from kaizen.providers.local import LocalProvider

    cases = [c for c in json.loads(Path(args.cases).read_text(encoding="utf-8"))
             if usable(c, args.include_unreviewed)]
    provider = LocalProvider(args.model)
    results = {"model": args.model, "runs": args.runs, "cases": len(cases), "prompts": {}}
    for name in args.prompts.split(","):
        res = asyncio.run(run(cases, PROMPTS[name], provider, args.runs))
        results["prompts"][name] = res
        a = res["all"]
        print(f"{name:9s} recall {a['fact_recall']} (lenient {a['fact_recall_lenient']}), "
              f"false positives {a['false_pos']}/{a['negatives']}, dropped {a['dropped_replies']}, "
              f"{a['mean_seconds']}s/call", flush=True)
        for split in ("dev", "test"):
            if split in res:
                s = res[split]
                print(f"   {split}: recall {s['fact_recall']}, false positives {s['false_pos']}/{s['negatives']}", flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
