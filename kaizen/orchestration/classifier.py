"""Routing classifier: logistic regression on small CPU sentence embeddings.

Keyword triage overfits (see the routing rows in kaizen/evals/scenarios/
2-routing.toml). This classifier embeds the message with bge-small-en-v1.5
(fastembed, ONNX on the CPU, about 4 ms a message once loaded) and scores it
with weights trained on the dev routing rows by evals/scripts/train_router.py.

It is optional. Without the `router` extra (fastembed), without the model in
the local cache, or on any error, :func:`frontier_probability` returns None and
the router falls back to the keyword rules. The model is never downloaded at
run time: fetch it once with `python -m kaizen.orchestration.classifier --fetch`.
It lives in KAIZEN_EMBED_CACHE (default ~/.cache/kaizen/fastembed), not in the
temp folder, where routine cleanup would silently switch routing back to the
rules. It always runs on the CPU, never the GPU.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
WEIGHTS_PATH = Path(__file__).with_name("router_weights.json")

log = logging.getLogger(__name__)


_model: Any | None = None


def cache_dir() -> Path:
    return Path(os.environ.get("KAIZEN_EMBED_CACHE") or "~/.cache/kaizen/fastembed").expanduser()


def embedder(allow_download: bool = False) -> Any | None:
    """The fastembed model from the local cache, or None if unavailable.
    A successful load is kept; a failed one is retried on the next call."""
    global _model
    if _model is not None:
        return _model
    try:
        from fastembed import TextEmbedding

        _model = TextEmbedding(
            EMBED_MODEL,
            cache_dir=str(cache_dir()),
            local_files_only=not allow_download,
            cuda=False,
        )
    except Exception as exc:  # not installed, not cached, onnxruntime problem
        log.info("routing classifier unavailable (%s); using keyword rules", exc)
        return None
    return _model


@lru_cache(maxsize=1)
def _weights() -> dict | None:
    try:
        data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        ok = (
            data.get("model") == EMBED_MODEL
            and len(data["weights"]) == 384
            and all(isinstance(v, (int, float)) for v in data["weights"])
            and isinstance(data["bias"], (int, float))
            and data["variant"] in ("classifier", "stakes+classifier")
        )
    except (AttributeError, KeyError, TypeError):
        return None
    return data if ok else None


def variant() -> str | None:
    data = _weights()
    return data["variant"] if data else None


def frontier_probability(text: str) -> float | None:
    """Probability that ``text`` needs the frontier tier, or None to fall back."""
    data = _weights()
    model = embedder() if data else None
    if data is None or model is None:
        return None
    try:
        vector = next(iter(model.embed([text])))
    except Exception as exc:
        log.warning("routing classifier failed (%s); using keyword rules", exc)
        return None
    z = data["bias"] + sum(float(a) * b for a, b in zip(vector, data["weights"]))
    return 1 / (1 + math.exp(-max(-60.0, min(60.0, z))))


if __name__ == "__main__":
    if "--fetch" in sys.argv:
        print("ready" if embedder(allow_download=True) is not None else "fastembed is not installed")
