"""Optional LLM-as-judge for explanation quality (needs ANTHROPIC_API_KEY).

    python -m evals.judge --backend claude --limit 40

Deterministic checks already cover what can be checked exactly (IDs, prices,
cited features, constraints). The judge scores only what code can't: whether a
reason addresses the shopper's stated need, is accurate to the catalog row, and
is clear. Guard rails for the judge itself:
  * a different model than the generator (set SHOPASSIST_JUDGE_MODEL);
  * a fixed 1-to-5 rubric with anchors, scored per criterion, temperature 0;
  * the judge sees the catalog row, so "accurate" is checkable, not vibes;
  * before trusting it, hand-score 20 items and report agreement (see docs/EVALS.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from statistics import mean

from evals.run import Harness, load
from shopassist.backends.claude import ClaudeClient

JUDGE_MODEL = os.environ.get("SHOPASSIST_JUDGE_MODEL", "claude-opus-5-5")
RUBRIC = """You grade one product recommendation reason. Score each criterion 1 to 5.
need_fit: 5 = speaks directly to the shopper's stated needs; 3 = generic but not wrong; 1 = ignores the need.
accuracy: 5 = every claim is supported by the catalog row; 3 = vague; 1 = any claim the row contradicts or lacks.
clarity: 5 = plain, specific, one or two sentences; 3 = wordy or jargon; 1 = confusing.
Call grade exactly once."""
TOOL = {"name": "grade", "description": "Record scores.", "input_schema": {
    "type": "object", "required": ["need_fit", "accuracy", "clarity", "note"],
    "properties": {k: {"type": "integer", "minimum": 1, "maximum": 5} for k in ("need_fit", "accuracy", "clarity")}
    | {"note": {"type": "string", "maxLength": 200}}}}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="claude")
    ap.add_argument("--limit", type=int, default=40)
    a = ap.parse_args()
    h = Harness(a.backend)
    judge = ClaudeClient()
    scores: list[dict] = []
    for c in [x for x in load("turns.jsonl") if x["expect"]["path"] == "recommend"][: a.limit]:
        s = h.session(c["id"], c.get("context"))
        r = await s.send(c["message"], run_summary=False)
        for p in r.products:
            row = h.cat.to_candidate(p.id).model_dump(mode="json")
            user = json.dumps({"shopper_message": c["message"], "reason": p.reason, "catalog_row": row})
            data, _ = await judge.tool_call(name="judge", model=JUDGE_MODEL, system=RUBRIC, user=user, tool=TOOL, max_tokens=200)
            scores.append({"id": c["id"], "product": p.id, **data})
    out = {k: round(mean(s[k] for s in scores), 2) for k in ("need_fit", "accuracy", "clarity")} if scores else {}
    print(json.dumps({"n": len(scores), "means": out, "lowest": sorted(scores, key=lambda s: s["accuracy"])[:5]}, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
