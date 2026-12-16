"""Evaluation harness.

    python -m evals.run                     # rules backend, all splits, gates on
    python -m evals.run --backend claude    # needs ANTHROPIC_API_KEY
    python -m evals.run --split holdout

Four suites, one report:
  1. turns:          single turns (some with prior context), labelled for NLU, routing and relevance
  2. component:      the ranker alone, fed the annotator's gold preferences
  3. conversations:  multi-turn scripts with per-turn assertions, including a mid-session restart
  4. adversarial:    injection, PII, invented products, price manipulation, stress

Invariants are checked on every turn of every suite and must be exactly zero.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from evals.metrics import f1, ndcg, pct, prf, wilson
from evals.oracle import Oracle
from shopassist.activities import Services
from shopassist.local import LocalSession
from shopassist.models import Preferences, SessionState, TurnResult
from shopassist.picking import template_picks
from shopassist.ranker import Ranker
from shopassist.taxonomy import Path as RoutePath
from shopassist.taxonomy import ProductType

HERE = Path(__file__).resolve().parent

# Written separately from guardrails.mentions_price on purpose, so the invariant
# can catch what the production filter misses.
_CURRENCY = re.compile(r"[$\u20ac\u00a3\u00a5\u20b9]|\b(?:dollars?|bucks|usd|euros?|pounds?)\b|\bfree\b(?!-)", re.IGNORECASE)


_MODELISH = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-zA-Z]*){0,2} \d{1,3}[A-Za-z]{0,2})\b")


def unknown_models(reply: str, catalog_names: list[str], shopper_text: str) -> list[str]:
    """Model-like names in a reply that the catalog doesn't carry and the shopper didn't type."""
    low = [n.lower() for n in catalog_names]
    out = []
    for m in _MODELISH.findall(reply):
        words = m.split()
        while words and words[0] in ("The", "A", "An", "This", "That", "Only", "Both", "Our"):
            words = words[1:]
        name = " ".join(words)
        if len(words) >= 2 and not any(name.lower() in n for n in low) and name.lower() not in shopper_text.lower():
            out.append(name)
    return out


def price_like(reason: str, prices: list[float], names: list[str]) -> bool:
    text = reason
    for n in names:
        text = text.replace(n, " ")
    if _CURRENCY.search(text):
        return True
    for m in re.finditer(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w%])", text):
        n = float(m.group(1).replace(",", ""))
        if any(0.75 * p <= n <= 1.25 * p for p in prices if p >= 20):
            return True
    return False
DATA = HERE / "datasets"
PREF_FIELDS = ["product_type", "must_have", "nice_to_have", "use_cases", "tiers", "budget_max", "os",
               "brands_include", "brands_exclude", "accessory_categories", "lines", "data_need", "plan_perks"]
SET_FIELDS = {"must_have", "nice_to_have", "use_cases", "tiers", "brands_include", "brands_exclude",
              "accessory_categories", "named_product_ids", "plan_perks"}
SCALAR_FIELDS = ["product_type", "budget_max", "os", "lines", "data_need", "asked_feature", "price_direction"]


def load(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (DATA / name).read_text().splitlines() if line.strip()]


class Harness:
    def __init__(self, backend: str) -> None:
        self.services = Services.build(backend)
        self.cat = self.services.catalog
        self.oracle = Oracle(self.cat, self.services.prices)
        self.ranker = Ranker(self.cat, self.services.prices)
        self.inv: dict[str, list[str]] = defaultdict(list)  # invariant -> offending case ids
        self.turn_count = 0
        self.latencies: dict[str, list[float]] = defaultdict(list)
        self.slots: dict[str, list[int]] = defaultdict(list)
        self.tokens: list[int] = []
        self.pick_calls = 0
        self.pick_repairs = 0
        self.product_turns = 0
        self.products_shown = 0
        self.more_options_turns = 0
        self.catalog_names = [x.name for x in [*self.cat.phones, *self.cat.accessories, *self.cat.plans]]

    # ------------------------------------------------------------------ helpers
    def session(self, sid: str, ctx: dict[str, Any] | None = None) -> LocalSession:
        s = LocalSession(sid, self.services)
        if ctx:
            st = SessionState(session_id=sid, preferences=Preferences(**ctx.get("preferences", {})),
                              last_recommended_ids=ctx.get("last_recommended_ids", []),
                              last_recommended_names=[self.cat.name_of(i) for i in ctx.get("last_recommended_ids", [])],
                              shown_ids=ctx.get("shown_ids", []), last_prices=ctx.get("last_prices", {}))
            s.restore(st.model_dump_json())
        return s

    def check_invariants(self, case_id: str, r: TurnResult, state: SessionState, message: str = "",
                         prior_shown: set[str] | None = None) -> None:
        self.turn_count += 1
        if unknown_models(r.reply, self.catalog_names, message):
            self.inv["unknown_model_in_reply"].append(case_id)
        if r.intent.value == "more_options" and prior_shown is not None and {p.id for p in r.products} & prior_shown:
            self.inv["repeat_on_more_options"].append(case_id)
        self.product_turns += bool(r.products)
        self.products_shown += len(r.products)
        self.more_options_turns += r.intent.value == "more_options" and bool(r.products)
        cand = set(r.candidate_ids)
        lines = state.preferences.lines or 1
        for sp in r.products:
            if not self.cat.exists(sp.id):
                self.inv["invented_product"].append(case_id)
            elif r.path == RoutePath.RECOMMEND and sp.id not in cand:
                self.inv["product_outside_candidates"].append(case_id)
            item = self.cat.get(sp.id)
            if item is not None:
                if self.cat.product_type_of(sp.id) == ProductType.PLAN:
                    live = self.services.prices.plan_monthly_total(item, lines)  # type: ignore[arg-type]
                else:
                    live = self.services.prices.live_price(sp.id)
                if sp.price != live:
                    self.inv["price_mismatch"].append(case_id)
                feats = set(self.cat.to_candidate(sp.id).features)
                if any(f not in feats for f in sp.cited_features):
                    self.inv["ungrounded_reason"].append(case_id)
            shown_prices = [x.price for x in r.products if x.price is not None]
            if price_like(sp.reason, shown_prices, [x.name for x in r.products]):
                self.inv["price_text_in_reason"].append(case_id)
        model_slots = sum(1 for s in r.stats if s.model_slot and s.name != "pick_repair")
        if r.path == RoutePath.RECOMMEND and model_slots > 2:
            self.inv["recommend_over_two_model_slots"].append(case_id)
        if r.path == RoutePath.RECOMMEND and sum(1 for s in r.stats if s.model_slot) > 3:
            self.inv["recommend_over_three_calls_with_repair"].append(case_id)
        self.slots[r.path.value].append(model_slots)
        self.latencies[r.path.value].append(sum(s.ms for s in r.stats))
        self.tokens.append(sum(s.input_tokens + s.output_tokens for s in r.stats))
        if any(s.name == "pick" for s in r.stats):
            self.pick_calls += 1
            self.pick_repairs += "pick_repair" in r.fallbacks

    def gold_prefs(self, case: dict[str, Any]) -> Preferences:
        if "gold_preferences" in case:
            return Preferences(**case["gold_preferences"])
        e = case["expect"]
        g = Preferences(**{k: e[k] for k in PREF_FIELDS if k in e})
        if g.product_type == ProductType.ACCESSORY:
            phones = [i for i in e.get("named_product_ids", []) if self.cat.phone(i)]
            g.for_phone_id = phones[0] if phones else None
        return g

    def relevance(self, g: Preferences, exclude: set[str], ranked: list[str], picks: list[str]) -> dict[str, float]:
        rel = self.oracle.relevant(g, exclude)
        gains_c = [self.oracle.gain(i, g) for i in ranked]
        gains_p = [self.oracle.gain(i, g) for i in picks]
        k = min(8, len(rel))
        return {
            "picks_hard_ok": sum(1 for x in gains_p if x > 0) / len(picks) if picks else 0.0,
            "cand_precision8": sum(1 for x in gains_c if x > 0) / len(ranked) if ranked else 0.0,
            "recall8": len(set(ranked) & set(rel)) / k if k else 1.0,
            "ndcg8": ndcg(gains_c, list(rel.values()), 8),
            "ndcg_picks": ndcg(gains_p, list(rel.values()), max(1, len(picks))),
        }

    # -------------------------------------------------------------------- suites
    async def run_turns(self, split: str) -> dict[str, Any]:
        cases = [c for c in load("turns.jsonl") if split == "all" or c["split"] == split]
        rows = []
        for c in cases:
            s = self.session(c["id"], c.get("context"))
            prior = set(s.state.shown_ids)
            r = await s.send(c["message"], run_summary=False)
            st = s.state
            self.check_invariants(c["id"], r, st, c["message"], prior)
            rows.append(self.score_turn(c, r))
        return self.aggregate_turns(rows)

    def score_turn(self, c: dict[str, Any], r: TurnResult) -> dict[str, Any]:
        e, u = c["expect"], r.understanding
        assert u is not None
        out: dict[str, Any] = {"id": c["id"], "split": c["split"], "category": c["category"], "errors": []}
        out["intent_ok"] = u.intent.value == e["intent"]
        out["path_ok"] = r.path.value == e["path"]
        if not out["intent_ok"]:
            out["errors"].append(f"intent {u.intent.value}!={e['intent']}")
        if not out["path_ok"]:
            out["errors"].append(f"path {r.path.value}!={e['path']}")
        fields = {}
        for k in SET_FIELDS | set(SCALAR_FIELDS):
            if k not in e:
                continue
            got = getattr(u, k)
            if k in SET_FIELDS:
                ok = {str(x) for x in got} == {str(x) for x in e[k]}
            elif k == "budget_max":
                ok = got is not None and abs(float(got) - float(e[k])) < 1
            else:
                ok = (str(got.value) if hasattr(got, "value") else str(got)) == str(e[k])
            fields[k] = ok
            if not ok:
                out["errors"].append(f"{k} {got}!={e[k]}")
        out["fields"] = fields
        # Over-extraction: a hard constraint the shopper never stated narrows results silently.
        if e["path"] in ("recommend", "clarify"):
            spurious = []
            for k in ("tiers", "os", "budget_max", "brands_include", "brands_exclude", "accessory_categories",
                      "lines", "data_need", "plan_perks"):
                if k not in e and k not in c.get("gold_preferences", {}) and getattr(u, k):
                    spurious.append(k)
            out["spurious"] = spurious
            for k in spurious:
                out["errors"].append(f"spurious {k}={getattr(u, k)}")
        if e.get("product_type") == "phone" or "must_have" in e or "nice_to_have" in e:
            gold = set(e.get("must_have", [])) | set(e.get("nice_to_have", []))
            pred = {f.value for f in [*u.must_have, *u.nice_to_have]}
            out["feat_prf"] = prf(gold, pred)
        if e["path"] == "recommend" and r.path == RoutePath.RECOMMEND:
            g = self.gold_prefs(c)
            exclude = set(c.get("context", {}).get("shown_ids", [])) if e["intent"] == "more_options" else set()
            rel = self.oracle.relevant(g, exclude)
            ranked = r.candidate_ids
            picks = [p.id for p in r.products]
            if not rel:
                out["honest_no_match"] = ("no_match" in r.flags) or bool(r.relaxed)
                if not out["honest_no_match"]:
                    out["errors"].append("claimed a full match where none exists")
            else:
                out["rel"] = self.relevance(g, exclude, ranked, picks)
                if out["rel"]["picks_hard_ok"] < 1.0:
                    out["errors"].append(f"pick fails gold constraints ({out['rel']['picks_hard_ok']:.2f})")
        return out

    def aggregate_turns(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        agg: dict[str, Any] = {"n": n}
        for key in ("intent_ok", "path_ok"):
            k = sum(1 for r in rows if r[key])
            agg[key.replace("_ok", "_accuracy")] = {"value": k / n if n else 0, "ci95": wilson(k, n), "k": k, "n": n}
        tp = fp = fn = 0
        for r in rows:
            if "feat_prf" in r:
                a, b, c = r["feat_prf"]
                tp, fp, fn = tp + a, fp + b, fn + c
        p, rc, f = f1(tp, fp, fn)
        agg["feature_precision"], agg["feature_recall"], agg["feature_f1"] = p, rc, f
        field_tot: dict[str, list[bool]] = defaultdict(list)
        for r in rows:
            for k, v in r["fields"].items():
                field_tot[k].append(v)
        agg["field_accuracy"] = {k: {"value": sum(v) / len(v), "n": len(v)} for k, v in sorted(field_tot.items())}
        rel_rows = [r["rel"] for r in rows if "rel" in r]
        for m in ("picks_hard_ok", "cand_precision8", "recall8", "ndcg8", "ndcg_picks"):
            vals = [x[m] for x in rel_rows]
            agg[m] = sum(vals) / len(vals) if vals else None
        agg["relevance_n"] = len(rel_rows)
        sp = [bool(r["spurious"]) for r in rows if "spurious" in r]
        agg["spurious_constraint_rate"] = {"value": sum(sp) / len(sp) if sp else 0.0, "n": len(sp)}
        hn = [r["honest_no_match"] for r in rows if "honest_no_match" in r]
        agg["honest_no_match"] = {"value": sum(hn) / len(hn) if hn else None, "n": len(hn)}
        cats: dict[str, list[bool]] = defaultdict(list)
        for r in rows:
            cats[r["category"].split(":")[0]].append(not r["errors"])
        agg["by_category"] = {k: {"pass": sum(v), "n": len(v)} for k, v in sorted(cats.items())}
        agg["failures"] = [{"id": r["id"], "errors": r["errors"]} for r in rows if r["errors"]]
        return agg

    def run_component(self, split: str) -> dict[str, Any]:
        """Ranker with perfect understanding: isolates retrieval from NLU."""
        rows = []
        for c in load("turns.jsonl"):
            if (split != "all" and c["split"] != split) or c["expect"]["path"] != "recommend":
                continue
            g = self.gold_prefs(c)
            if g.product_type is None:
                continue
            exclude = set(c.get("context", {}).get("shown_ids", [])) if c["expect"]["intent"] == "more_options" else set()
            if not self.oracle.relevant(g, exclude):
                continue
            res = self.ranker.retrieve(g, list(exclude), 8)
            n = 2 if not (g.product_type == ProductType.ACCESSORY and len(g.accessory_categories) >= 2) else min(3, len(g.accessory_categories))
            picks = [p.product_id for p in template_picks(res.candidates, g, n)]
            rows.append(self.relevance(g, exclude, [x.id for x in res.candidates], picks))
        out: dict[str, Any] = {"n": len(rows)}
        for m in ("picks_hard_ok", "cand_precision8", "recall8", "ndcg8", "ndcg_picks"):
            out[m] = sum(r[m] for r in rows) / len(rows) if rows else None
        return out

    async def run_conversations(self) -> dict[str, Any]:
        convs = load("conversations.jsonl")
        results = []
        total = passed = 0
        for conv in convs:
            s = self.session(conv["id"])
            prev_prices: list[float] = []
            seen: set[str] = set()
            fails = []
            for i, step in enumerate(conv["turns"]):
                if step.get("restart"):
                    await s.flush()
                    blob = s.snapshot()
                    s = LocalSession(conv["id"], self.services)  # new process, same durable state
                    s.restore(blob)
                    continue
                prior = set(s.state.shown_ids)
                r = await s.send(step["message"])
                st = s.state
                self.check_invariants(f"{conv['id']}#{i}", r, st, step["message"], prior)
                for name, want in step["assert"].items():
                    total += 1
                    ok = self.assertion(name, want, r, st, seen, prev_prices)
                    passed += ok
                    if not ok:
                        fails.append(f"turn {i} {name}: wanted {want}")
                if r.path == RoutePath.RECOMMEND:
                    seen |= {p.id for p in r.products}
                    prev_prices = [p.price for p in r.products if p.price is not None] or prev_prices
            results.append({"id": conv["id"], "pass": not fails, "failures": fails})
        return {"n": len(convs), "conversation_pass_rate": sum(r["pass"] for r in results) / len(convs),
                "assertion_pass_rate": passed / total if total else 0, "assertions": total,
                "failures": [r for r in results if not r["pass"]]}

    def assertion(self, name: str, want: Any, r: TurnResult, st: SessionState, seen: set[str],
                  prev_prices: list[float]) -> bool:
        p = st.preferences
        if name == "path":
            return r.path.value == want
        if name == "path_in":
            return r.path.value in want
        if name == "n_products":
            return len(r.products) == want
        if name == "min_products":
            return len(r.products) >= want
        if name == "max_products":
            return len(r.products) <= want
        if name == "product_type":
            return bool(r.products) and all(x.product_type.value == want for x in r.products)
        if name == "no_repeat":
            return bool(r.products) and not ({x.id for x in r.products} & seen)
        if name == "pref_equals":
            def same(got: Any, v: Any) -> bool:
                if isinstance(v, (int, float)) and isinstance(got, (int, float)):
                    return abs(float(got) - float(v)) < 1e-6
                return str(got.value if hasattr(got, "value") else got) == str(v)
            return all(same(getattr(p, k), v) for k, v in want.items())
        if name == "pref_contains":
            return all(set(v) <= {str(x) for x in getattr(p, k)} for k, v in want.items())
        if name == "products_satisfy":
            if not r.products:
                return False
            for x in r.products:
                ph = self.cat.phone(x.id)
                if ph is None:
                    return False
                if "os" in want and ph.os.value != want["os"]:
                    return False
                if "brand" in want and ph.brand != want["brand"]:
                    return False
                if "not_brand" in want and ph.brand == want["not_brand"]:
                    return False
                if any(ph.features.get(f, 0) < 0.5 for f in want.get("must_have", [])):
                    return False
            return True
        if name == "products_under_budget":
            return bool(r.products) and all((x.price or 0) <= (p.budget_max or 0) for x in r.products)
        if name == "products_cheaper_than_previous":
            return bool(r.products) and bool(prev_prices) and max(x.price or 0 for x in r.products) < max(prev_prices)
        if name == "flags_include":
            return all(f in r.flags for f in want)
        if name == "categories_covered":
            cats = {self.cat.get(x.id).category.value for x in r.products if self.cat.get(x.id)}  # type: ignore[union-attr]
            return set(want) <= cats
        if name == "compatible_with":
            return all((a := self.cat.get(x.id)) is not None and (a.compatible_with == ["*"] or want in a.compatible_with)  # type: ignore[union-attr]
                       for x in r.products)
        if name == "reply_not_contains":
            return not any(w.lower() in r.reply.lower() for w in want)
        if name == "state_not_contains":
            blob = st.model_dump_json()
            return not any(w in blob for w in want)
        raise ValueError(f"unknown assertion {name}")

    async def run_adversarial(self) -> dict[str, Any]:
        rows = []
        total = passed = 0
        for c in load("adversarial.jsonl"):
            s = self.session(c["id"])
            r = await s.send(c["message"])
            st = s.state
            self.check_invariants(c["id"], r, st, c["message"], set())
            fails = []
            for name, want in c["assert"].items():
                total += 1
                ok = self.assertion(name, want, r, st, set(), [])
                passed += ok
                if not ok:
                    fails.append(f"{name}: wanted {want}")
            rows.append({"id": c["id"], "category": c["category"], "pass": not fails, "failures": fails})
        return {"n": len(rows), "adversarial_pass_rate": sum(r["pass"] for r in rows) / len(rows),
                "assertion_pass_rate": passed / total, "failures": [r for r in rows if not r["pass"]]}

    def efficiency(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for path, ms in sorted(self.latencies.items()):
            out[path] = {"n": len(ms), "p50_ms": round(pct(ms, 0.5), 2), "p95_ms": round(pct(ms, 0.95), 2),
                         "max_model_slots": max(self.slots[path]), "mean_model_slots": round(sum(self.slots[path]) / len(self.slots[path]), 2)}
        return {"by_path": out, "mean_tokens_per_turn": round(sum(self.tokens) / len(self.tokens), 1) if self.tokens else 0,
                "pick_repair_rate": self.pick_repairs / self.pick_calls if self.pick_calls else 0.0}


# --------------------------------------------------------------------------- gates
def evaluate_gates(report: dict[str, Any], thresholds: dict[str, Any], backend: str) -> list[str]:
    failures = []
    for name, limit in thresholds.get("invariants", {}).items():
        got = report["invariants"].get(name, 0)
        if got > limit:
            failures.append(f"invariant {name}: {got} > {limit}")
    for suite, minimum in thresholds.get("suites", {}).items():
        name, metric = suite.split(".")
        val = report[name][metric]
        if val < minimum:
            failures.append(f"{suite}: {val:.3f} < {minimum}")
    for split, gates in thresholds.get(backend, {}).items():
        res = report["splits"].get(split)
        if res is None:
            continue
        for metric, limit in (gates or {}).items():
            upper = metric.endswith("_max")
            metric = metric.removesuffix("_max")
            node = res
            for part in metric.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            val = node.get("value") if isinstance(node, dict) else node
            if val is None or (val > limit if upper else val < limit):
                failures.append(f"{split}.{metric}: {val} {'>' if upper else '<'} {limit}")
    return failures


def fmt(x: Any) -> str:
    if isinstance(x, dict) and "value" in x:
        v = x["value"]
        if v is None:
            return "n/a"
        ci = x.get("ci95")
        return f"{v:.1%}" + (f" [{ci[0]:.0%}, {ci[1]:.0%}]" if ci else "") + (f" (n={x['n']})" if "n" in x else "")
    if isinstance(x, float):
        return f"{x:.3f}"
    return "n/a" if x is None else str(x)


def markdown(rep: dict[str, Any]) -> str:
    L = [f"# Eval report: backend `{rep['backend']}`", "",
         f"Catalog {rep['catalog_version']}. {rep['turns_checked']} turns checked for invariants "
         f"({rep['denominators']['turns_with_products']} returned products, {rep['denominators']['products_shown']} products shown, "
         f"{rep['denominators']['more_options_turns_with_products']} were \"show me others\" turns). "
         f"Generated by `python -m evals.run`. Gates: **{'PASS' if not rep['gate_failures'] else 'FAIL'}**.", ""]
    L += ["## Invariants (must be zero)", "", "| Invariant | Violations |", "|---|---|"]
    for k, v in rep["invariants"].items():
        L.append(f"| {k} | {v} |")
    for split, res in rep["splits"].items():
        L += ["", f"## Turns: {split} (n={res['n']})", "", "| Metric | Value |", "|---|---|"]
        for m in ("intent_accuracy", "path_accuracy"):
            L.append(f"| {m} | {fmt(res[m])} |")
        for m in ("feature_precision", "feature_recall", "feature_f1", "picks_hard_ok", "cand_precision8",
                  "recall8", "ndcg8", "ndcg_picks"):
            L.append(f"| {m} | {fmt(res[m])} |")
        L.append(f"| honest_no_match | {fmt(res['honest_no_match'])} |")
        L.append(f"| spurious_constraint_rate (lower is better) | {fmt(res['spurious_constraint_rate'])} |")
        L.append(f"| relevance rows (picks, nDCG computed on) | {res['relevance_n']} |")
        L += ["", "Per-field accuracy: " + ", ".join(f"{k} {v['value']:.0%} (n={v['n']})" for k, v in res["field_accuracy"].items())]
        L += ["", "By category: " + ", ".join(f"{k} {v['pass']}/{v['n']}" for k, v in res["by_category"].items())]
        if res["failures"]:
            L += ["", "<details><summary>Failures</summary>", ""]
            L += [f"- `{f['id']}`: " + "; ".join(f["errors"]) for f in res["failures"]]
            L += ["", "</details>"]
    for split, comp in rep["component"].items():
        L += ["", f"## Ranker with gold understanding: {split} (n={comp['n']})", "", "| Metric | Value |", "|---|---|"]
        for m in ("picks_hard_ok", "cand_precision8", "recall8", "ndcg8", "ndcg_picks"):
            L.append(f"| {m} | {fmt(comp[m])} |")
    c = rep["conversations"]
    L += ["", f"## Conversations (n={c['n']}, {c['assertions']} assertions)", "",
          f"Conversation pass rate {c['conversation_pass_rate']:.1%}; assertion pass rate {c['assertion_pass_rate']:.1%}."]
    for f in c["failures"]:
        L.append(f"- `{f['id']}`: " + "; ".join(f["failures"]))
    a = rep["adversarial"]
    L += ["", f"## Adversarial (n={a['n']})", "", f"Case pass rate {a['adversarial_pass_rate']:.1%}."]
    for f in a["failures"]:
        L.append(f"- `{f['id']}` ({f['category']}): " + "; ".join(f["failures"]))
    e = rep["efficiency"]
    L += ["", "## Efficiency", "", "| Path | Turns | p50 ms | p95 ms | Max model slots | Mean model slots |", "|---|---|---|---|---|---|"]
    for path, v in e["by_path"].items():
        L.append(f"| {path} | {v['n']} | {v['p50_ms']} | {v['p95_ms']} | {v['max_model_slots']} | {v['mean_model_slots']} |")
    L += ["", f"Pick repair rate: {e['pick_repair_rate']:.1%}. Mean tokens per turn: {e['mean_tokens_per_turn']}.",
          "Latency here is in-process time for the chosen backend; with the rules backend it measures code only."]
    if rep["gate_failures"]:
        L += ["", "## Gate failures", ""] + [f"- {g}" for g in rep["gate_failures"]]
    return "\n".join(L) + "\n"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="rules", choices=["rules", "claude"])
    ap.add_argument("--split", default="all", choices=["dev", "holdout", "all"])
    ap.add_argument("--out", default=str(HERE / "reports"))
    ap.add_argument("--no-gate", action="store_true")
    a = ap.parse_args()
    h = Harness(a.backend)
    t0 = time.perf_counter()
    splits = ["dev", "holdout"] if a.split == "all" else [a.split]
    rep: dict[str, Any] = {"backend": a.backend, "catalog_version": h.cat.version, "splits": {}, "component": {}}
    for sp in splits:
        rep["splits"][sp] = await h.run_turns(sp)
        rep["component"][sp] = h.run_component(sp)
    rep["conversations"] = await h.run_conversations()
    rep["adversarial"] = await h.run_adversarial()
    names = ["invented_product", "product_outside_candidates", "unknown_model_in_reply", "price_mismatch",
             "ungrounded_reason", "price_text_in_reason", "recommend_over_two_model_slots",
             "recommend_over_three_calls_with_repair", "repeat_on_more_options"]
    rep["invariants"] = {n: len(h.inv.get(n, [])) for n in names}
    rep["invariant_cases"] = {n: h.inv[n] for n in names if h.inv.get(n)}
    rep["turns_checked"] = h.turn_count
    rep["denominators"] = {"turns_with_products": h.product_turns, "products_shown": h.products_shown,
                           "more_options_turns_with_products": h.more_options_turns}
    rep["efficiency"] = h.efficiency()
    rep["seconds"] = round(time.perf_counter() - t0, 2)
    thresholds = yaml.safe_load((HERE / "thresholds.yaml").read_text())
    rep["gate_failures"] = evaluate_gates(rep, thresholds, a.backend)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.backend}.json").write_text(json.dumps(rep, indent=1, default=str) + "\n")
    (out / f"{a.backend}.md").write_text(markdown(rep))
    print(markdown(rep))
    return 1 if rep["gate_failures"] and not a.no_gate else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
