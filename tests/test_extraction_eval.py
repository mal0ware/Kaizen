"""Scoring in evals/scripts/extraction_eval.py and the labelling page builder."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "evals" / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ev = _load("extraction_eval")
page = _load("label_page")
POS = {"id": "p", "facts": [{"fact": "editor", "needles": ["neovim"]}], "verdict": "right"}
NEG = {"id": "n", "facts": [], "verdict": "right"}


def test_needles_match_whole_words_only():
    from kaizen.memory.base import Fact

    assert ev.caught(["ai"], [Fact("user", "uses", "AI tools")])
    assert not ev.caught(["ai"], [Fact("user", "said", "hi again")])


def test_flat_array_counts_only_with_lenient_parser():
    s = ev.Score()
    s.add(POS, '["user", "editor", "neovim"]', 1.0)
    out = s.summary()
    assert (out["caught"], out["caught_lenient"], out["dropped_replies"]) == (0, 1, 1)


def test_negative_with_a_fact_is_a_false_positive():
    s = ev.Score()
    s.add(NEG, '[{"subject": "user", "attribute": "mood", "value": "tired"}]', 1.0)
    s.add(NEG, "[]", 1.0)
    assert s.summary()["false_pos_rate"] == 0.5


def test_usable_skips_wrong_skip_and_unreviewed():
    assert ev.usable(POS, False)
    assert not ev.usable({**POS, "verdict": "wrong"}, True)
    assert not ev.usable({**POS, "verdict": "skip"}, True)
    assert not ev.usable({**POS, "verdict": ""}, False)
    assert ev.usable({**POS, "verdict": ""}, True)
    assert not ev.usable({"facts": [{"fact": "x", "needles": []}], "verdict": "fixed"}, False)


def test_synthetic_set_is_well_formed():
    cases = json.loads((ROOT / "evals" / "sets" / "extraction_synthetic.json").read_text(encoding="utf-8"))
    assert len({c["id"] for c in cases}) == len(cases) == 96
    assert all(ev.usable(c, False) for c in cases)


def test_page_embeds_data_without_closing_the_script():
    html = page.build([{"id": 1, "date": "d", "text": "</script><b>x", "facts": [], "verdict": ""}])
    assert html.count("</script>") == 1
    html2 = page.build([{"id": 1, "text": "<!--<script>", "facts": [], "verdict": ""}])
    script = html2.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    assert "<" not in script.split("const ORIGINAL = ", 1)[1].split(";", 1)[0]
    assert "fetch(" not in html and "XMLHttpRequest" not in html
