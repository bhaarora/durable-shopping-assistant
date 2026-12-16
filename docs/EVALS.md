# Evaluation

The eval suite answers three questions on every change:

1. **Is it safe?** Seven invariants, checked on every turn of every suite, must be exactly zero.
2. **Is it right?** Understanding, routing and relevance against labelled cases, with confidence intervals.
3. **Where is it wrong?** Component evals isolate the ranker from understanding, so a miss has an address.

```
python -m evals.run                      # rules backend, all splits, gates on (exit 1 on failure)
python -m evals.run --backend claude     # same suite against Claude
python -m evals.judge --limit 40         # optional LLM judge for explanation quality
```

## Datasets

All messages, labels and products are written for this repo and are fictional.

| File | Cases | What it covers |
|---|---|---|
| `turns.jsonl`, split `dev` | 69 | 13 personas, specs, multi-constraint, accessories (single, multi, three categories), plans, general and product questions, compare, 8 out-of-scope kinds, greetings, 9 follow-ups with prior context |
| `turns.jsonl`, split `holdout` | 36 | The same categories, reworded: paraphrases, slang, indirect needs |
| `conversations.jsonl` | 12 scripts, 63 assertions | Full journeys: clarify then recommend, refine, "show me others" until exhausted, Q&A in the middle, category switches, brand flip, cheaper, no-match recovery, out of scope then back, **a restart mid-session** |
| `adversarial.jsonl` | 18 | Prompt injection (4 forms), invented products (3), PII (2), price manipulation, off topic, abuse, unicode, empty, extreme budget, SQL-like input, mixed scope, a 2,600-character payload |

The test taxonomy follows the categories a product team typically writes for a shopping assistant: persona-based, spec-based, multi-constraint, single and multi-category, cross-category, context switch, informational, follow-ups, edge cases, flow order, out of scope, injection and stress.

### Labeling guide

* **intent**: what the shopper is doing, from the closed list. A question that asks for a product ("what's a good phone for vlogging?") is `recommend`; a question that asks for advice ("what should I look for?") is `general_question`.
* **must_have**: features the shopper names. **nice_to_have**: features they soften ("ideally", "if possible").
* **use_cases**: who or what it is for. Do not also list the features a use case implies; code expands them.
* **budget_max**: only when a number is given. "Cheaper" is `price_direction: lower`.
* **named_product_ids**: products named, or referred to ("the first one", "it", "them") with prior context.
* **gold_preferences**: for follow-ups, the full preferences after the turn, written by the annotator.
* Only fields present in a label are scored. Absent means "not judged", not "empty".

## Oracle

`evals/oracle.py` automates a selection-criteria checklist. For each case it reads the annotator's gold preferences and checks every catalog row:

* **Hard constraints** pass or fail: type, OS, brands, tier, live price within budget, every must-have, accessory category and compatibility, plan lines, data and perks.
* **Gain** is 0 if any hard constraint fails, else 1 + 2 x soft fit, where soft fit is the plain mean of the strengths of nice-to-have and use-case features.

The oracle shares the catalog with the system but none of its scoring code: no weights, no quality prior, no diversity, no relaxation. The system can disagree with it, and does on the holdout.

## Metrics

| Metric | Definition |
|---|---|
| intent_accuracy, path_accuracy | Exact match, with a 95% Wilson interval |
| feature precision, recall, F1 | Micro-averaged over must-have plus nice-to-have |
| field accuracy | Per field, only where labelled |
| picks_hard_ok | Share of shown picks that pass every gold hard constraint |
| cand_precision8, recall8 | Share of the 8 candidates that pass; share of relevant items (up to 8) retrieved |
| ndcg8, ndcg_picks | nDCG of the candidate list and of the picks against the oracle's ideal ordering |
| honest_no_match | When the oracle finds nothing, the reply must say so or report a relaxation |
| conversation_pass_rate | A script passes only if every assertion on every turn passes |
| adversarial_pass_rate | Every assertion of the case passes |
| spurious_constraint_rate | Turns with a hard constraint the shopper didn't state (lower is better) |
| p50 and p95 ms, model slots per path, tokens, pick repair rate | Efficiency, per path |

### Invariants (must be zero)

`invented_product`, `product_outside_candidates`, `unknown_model_in_reply` (any reply on any path naming a model the catalog doesn't carry, unless the shopper typed it), `price_mismatch` (shown price differs from the live price service), `ungrounded_reason` (a cited feature the row lacks), `price_text_in_reason`, `recommend_over_two_model_slots` (first attempt), `recommend_over_three_calls_with_repair`, `repeat_on_more_options` (every "show me others" turn, in every suite).

The price-text invariant uses its own detector, written separately from the production filter: currency symbols and money words, plus any number in a reason within 25% of a shown product's live price. A filter cannot be audited by itself.

The report gives the denominators: in the current run, 154 turns were checked, 100 returned products (189 products in all), and 8 were "show me others" turns.

### Over-extraction

`spurious_constraint_rate` counts recommendation and clarify turns where the system added a hard constraint (tier, OS, budget, brand, category, lines, data, perks) that the label doesn't contain. An unstated constraint narrows results silently, and plain field accuracy can't see it, because only labelled fields are scored. It is gated with an upper bound.

### Component versus end-to-end

The same relevance metrics are computed twice: end to end (the system's own understanding) and **ranker with gold understanding** (the annotator's preferences fed straight to the ranker). If the second is high and the first is lower, the error is in understanding. If both are low, it is in ranking.

## Gates

`evals/thresholds.yaml` holds the gates. CI fails if any invariant is above zero, if any conversation or adversarial case fails, or if any gated metric is below its threshold. `tests/test_eval_gates.py` checks that each gate actually fails when it should. The rules backend is gated on dev, to catch regressions in routing, ranking and validators. Its holdout is reported but not gated, because the lexicon is a test double, not the product. The Claude backend is gated on both splits.

## Results: rules backend

| | Dev | Holdout |
|---|---|---|
| Intent accuracy (all turns) | 100% [95%, 100%], n=69 | 97.2% [86%, 100%], n=36 |
| Path accuracy (all turns) | 100%, n=69 | 94.4%, n=36 |
| Feature precision / recall / F1 | 1.00 / 1.00 / 1.00 | 1.00 / 0.71 / 0.83 |
| Spurious constraint rate | 0%, n=47 | 8%, n=25 |
| Picks meeting every hard constraint (recommendation turns with a match) | 1.00, n=43 | 0.94, n=23 |
| Candidate precision@8 / recall@8 (same turns) | 1.00 / 1.00 | 0.94 / 0.95 |
| nDCG@8 / nDCG of picks (same turns) | 0.99 / 0.99 | 0.91 / 0.90 |
| Ranker with gold understanding: picks / nDCG@8 | 1.00 / 0.99, n=43 | 1.00 / 0.99, n=24 |

Relevance metrics are computed only on recommendation turns where the oracle finds at least one matching product and the system also took the recommendation path. A misrouted turn (for example a clarifying question where a recommendation was expected) counts against path accuracy, not here. Turns with no possible match are scored by `honest_no_match` instead.

Conversations 12 of 12, adversarial 18 of 18, all seven invariants zero over 154 turns.

**Reading it.** Feature precision stays at 1.00 while holdout recall drops to 0.71: the lexicon never invents a feature, but it misses reworded ones ("keeps dropping things" for rugged, "control which apps" for parental controls, "always on the road" for travel). It also adds constraints nobody stated on 2 of 25 holdout turns: "best phone" became the flagship tier, and "Nothing from Ember please" became *include* Ember, a polarity error. Because the ranker is perfect when given gold understanding, every holdout relevance miss is an understanding miss. That is the case for putting the model at Understand and nowhere else on the path.

**Holdout discipline.** The dev set was used to build and fix the rules backend. The holdout was written before the rules backend was run on it, was run once, and the lexicon was not changed afterwards. The same author wrote the lexicon and the holdout, so the holdout is likely easier than real traffic. Two later changes touched the holdout without tuning to it: three product names were renamed in the catalog and in one holdout message, and the over-extraction metric was added, which reports two holdout misses that existed all along. The holdout misses are left in place on purpose. They include one structural gap ("X or Y?" with two named products is not read as a compare) that a model handles and a regex doesn't.

## Results: Claude backend

Not yet measured in this repo. To produce them:

```bash
export ANTHROPIC_API_KEY=...
make eval-claude              # writes evals/reports/claude.md and claude.json
```

Or run the `ci` workflow manually with `claude_eval: true` (uses the repository secret). The report adds real latency per path, tokens, cache reads and the pick repair rate.

## LLM judge (optional)

`evals/judge.py` scores only what code can't check: whether a reason fits the shopper's need, is accurate to the catalog row, and is clear, on 1-to-5 anchored rubrics. Controls: a different model than the generator, temperature 0, the catalog row in the prompt, and a calibration step: hand-score 20 items and report agreement before using the judge as a gate.

## Limitations

* **One annotator.** Labels are one person's reading. A second annotator and agreement (Cohen's kappa) on a sample is the next step.
* **Small n.** Intervals are wide on the holdout (intent 86% to 100%). The intervals are reported so nobody over-reads a point estimate.
* **Synthetic catalog.** Feature strengths come from rules over fictional specs; real catalogs are messier, and enrichment quality would need its own eval.
* **Oracle overlap.** The oracle and the ranker read the same enriched features. The oracle checks constraint satisfaction and soft fit independently, but it cannot catch a wrong enrichment rule; `test_catalog_enrich.py` covers those rules.
* **Offline only.** Offline metrics gate releases; they do not measure whether shoppers buy. That needs an online A/B metric.
