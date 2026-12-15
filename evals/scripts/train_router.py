"""Train the routing classifier on the dev rows; score the blind test set once.

    python evals/scripts/train_router.py                 # leave-one-out on dev, write weights
    python evals/scripts/train_router.py --score-test    # also print the blind test score

The classifier is logistic regression on bge-small-en-v1.5 sentence embeddings
(384 numbers, computed on the CPU by fastembed). Training data: the dev routing
rows in kaizen/evals/scenarios/2-routing.toml (routing-labelled-set and
routing-dev-set). The blind rows (routing-test-set) are never used to choose
anything: the variant and the regularisation strength are picked by
leave-one-out accuracy on dev, and --score-test only reports.

Variants compared on dev:
  classifier       the classifier alone
  stakes+classifier the keyword high-stakes rules force HARD, else the classifier

Writes kaizen/orchestration/router_weights.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json

import numpy as np

from kaizen.core.models import Message, Role
from kaizen.evals import load_scenarios
from kaizen.orchestration.classifier import EMBED_MODEL, WEIGHTS_PATH, embedder
from kaizen.orchestration.router import Difficulty, stakes, triage

DEV_IDS = ("routing-labelled-set", "routing-dev-set")
TEST_ID = "routing-test-set"
# Strongest regularisation first: on a leave-one-out tie the simpler model wins.
LAMBDAS = (1.0, 0.3, 0.1, 0.03, 0.01, 0.003, 0.001, 0.0003, 0.0001)


def rows(ids: tuple[str, ...]) -> list[dict]:
    out: list[dict] = []
    for s in load_scenarios():
        if s.id in ids:
            out.extend(s.cases)
    return out


def fit(x: np.ndarray, y: np.ndarray, lam: float, steps: int = 3000) -> tuple[np.ndarray, float]:
    """L2-regularised logistic regression by full-batch gradient descent."""
    w = np.zeros(x.shape[1])
    b = 0.0
    lr = 1.0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(x @ w + b)))
        grad = p - y
        w -= lr * (x.T @ grad / len(y) + lam * w)
        b -= lr * grad.mean()
    return w, b


def predict(x: np.ndarray, w: np.ndarray, b: float) -> np.ndarray:
    return 1 / (1 + np.exp(-(x @ w + b)))


def decide(variant: str, text: str, p: float) -> bool:
    """True = frontier."""
    if variant == "stakes+classifier" and stakes(text):
        return True
    return p >= 0.5


def loo(x: np.ndarray, y: np.ndarray, texts: list[str], lam: float, variant: str) -> int:
    correct = 0
    for i in range(len(y)):
        mask = np.arange(len(y)) != i
        w, b = fit(x[mask], y[mask], lam)  # same steps as the shipped model
        p = float(predict(x[i : i + 1], w, b)[0])
        correct += decide(variant, texts[i], p) == bool(y[i])
    return correct


def rules_frontier(text: str) -> bool:
    return triage(Message(role=Role.USER, content=text)) is Difficulty.HARD


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--score-test", action="store_true")
    args = ap.parse_args()

    model = embedder()
    if model is None:
        raise SystemExit(f"{EMBED_MODEL} is not available (pip install fastembed, and fetch the model once)")
    dev = rows(DEV_IDS)
    texts = [r["text"] for r in dev]
    x = np.array(list(model.embed(texts)))
    y = np.array([1.0 if r["want"] == "frontier" else 0.0 for r in dev])
    n = len(y)
    print(f"dev rows: {n} ({int(y.sum())} frontier)")
    print(f"rules on dev: {sum(rules_frontier(t) == bool(v) for t, v in zip(texts, y))}/{n}")

    best = None
    for variant in ("classifier", "stakes+classifier"):
        for lam in LAMBDAS:
            c = loo(x, y, texts, lam, variant)
            print(f"  leave-one-out {variant:18s} lambda={lam:<6} {c}/{n}")
            if best is None or c > best[0]:  # a tie keeps the earlier, simpler choice
                best = (c, variant, lam)
    assert best is not None
    c, variant, lam = best
    print(f"chosen: {variant}, lambda={lam} ({c}/{n} leave-one-out)")

    w, b = fit(x, y, lam)
    data_hash = hashlib.sha256(json.dumps(dev, sort_keys=True).encode()).hexdigest()[:16]
    WEIGHTS_PATH.write_text(json.dumps({
        "model": EMBED_MODEL, "variant": variant, "lambda": lam, "bias": b,
        "weights": [round(float(v), 6) for v in w], "trained_on": list(DEV_IDS), "rows": n,
        "dev_leave_one_out": f"{c}/{n}", "data_sha256_16": data_hash,
    }) + "\n", encoding="utf-8")
    print(f"wrote {WEIGHTS_PATH}")

    if args.score_test:
        test = rows((TEST_ID,))
        tt = [r["text"] for r in test]
        p = predict(np.array(list(model.embed(tt))), w, b)
        want = [r["want"] == "frontier" for r in test]
        got = [decide(variant, t, float(pi)) for t, pi in zip(tt, p)]
        print(f"blind test: classifier {sum(g == v for g, v in zip(got, want))}/{len(test)}, "
              f"rules {sum(rules_frontier(t) == v for t, v in zip(tt, want))}/{len(test)}")
        for t, g, v in zip(tt, got, want):
            if g != v:
                print(f"   MISS want {'frontier' if v else 'local'}: {t[:80]}")


if __name__ == "__main__":
    main()
