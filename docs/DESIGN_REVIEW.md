# Design review

A self-assessment of this repo against the bar for a production recommender on Temporal. Scores run from 1 (missing) to 5 (production grade, with evidence). A score needs evidence in the repo, not intent.

## Scorecard

| Area | Score | Evidence | Gap to 5 |
|---|---|---|---|
| Correctness controls | 4 | Strict-schema IDs plus validators; prices from code; price detector plus an independent eval detector; cited features checked; 7 invariants at zero over 154 turns (100 with products) | Reason text is checked for prices and unknown model names, not for every false claim; the optional judge covers accuracy and is uncalibrated |
| Recommendation quality | 4 | Ranker with gold understanding: picks 1.00, nDCG@8 0.99 on both splits; diversity by MMR; honest relaxation and diagnosis | Synthetic catalog, one annotator, no online metric |
| Understanding quality | 3 | Rules backend: holdout feature recall 0.71, intent 97% [86%, 100%], 8% of holdout turns add an unstated constraint; the Claude backend is wired with strict tool use and unit-tested with a fake API | The Claude backend has not been run through the eval gate |
| Reliability | 4 | Durable workflow state; idempotent turns across continue-as-new; typed retries; rules fallback; template picks; apology path for activity and data errors; a JSON round trip of state on every local turn | Temporal integration tests are written but have not run yet (see below) |
| Latency | 4 | Two model slots on every recommendation turn; code p95 under 3 ms in-process; summary after the reply | Real model latency not yet measured |
| Security and privacy | 4 | Redaction before model and history; closed outputs; read-only tools; injection flags; optional payload encryption, tested; secret scan in CI | No data retention policy or key rotation for the codec |
| Evaluability | 5 | Dev and holdout splits; independent oracle; component versus end-to-end; Wilson intervals; gates proven to fail | Second annotator and judge calibration |
| Operability | 3 | Per-call timings, tokens and fallbacks on every turn; Temporal UI shows each activity | No metrics export, dashboards or alerts |
| Maintainability | 4 | One runtime-neutral pipeline; closed vocabularies in one file; catalog rebuilt and diffed in CI; lint clean; 74 tests, 63 of which run without a Temporal server, including a 3,000-case fuzz test | Rules lexicon is long by nature |

## What each iteration caught

Each row is a defect found by a test, an eval run or a review pass, then fixed.

| # | Found by | Defect | Fix |
|---|---|---|---|
| 1 | Ranker smoke test | With only a budget cap, "cheaper is better" outweighed camera fit for a creator | Value weight 0.04 for a cap alone, 0.13 only for price-sensitive use cases |
| 2 | Ranker smoke test | An impossible ask (iOS plus stylus) returned nothing, with no explanation | Empty-state diagnosis names the blocking constraint and its trade |
| 3 | Unit test | A product name inside a longer one ("Halo 16" in "Halo 16 Pro XL") hid a second mention | Matcher scans every occurrence |
| 4 | Review | A one-word short name ("Junior") would match ordinary text ("junior high") | Brand-less short names must contain a digit or two words |
| 5 | Conversation suite | An exclusion-only follow-up ("anything but Halo") triggered a clarifying question | Exclusions count as a signal; clarify only on new needs |
| 6 | Conversation suite | After a no-match, "any OS is fine then" was read as a new need and dropped the stylus | A message that only removes constraints refines the current need |
| 7 | Conversation suite | "It needs hotspot" reset the plan (the verb "need" read as a new request) | A constraint with no product type named refines |
| 8 | Adversarial suite | "Is the Halo 17 out yet?" recommended Halo phones as if it existed | Unknown model names route to a "can't find it" answer, never a recommendation |
| 9 | Dev eval | When one accessory matched every requirement, a second that didn't was added to make two | Show fewer, never pad; relax only when nothing matches |
| 10 | Backend test | The installed model SDK was missing its HTTP dependency, so a real call would have failed | Dependency pinned in `pyproject.toml` |
| 11 | Lint on 3.11 | An f-string that only parses on Python 3.12 or later | Rewritten; suite run on a clean 3.11 environment |
| 12 | Packaging | Catalog data sat outside the package, so a normal install would ship without it | Data moved into the package |
| 13 | Review (Temporal) | A code activity failing after retries would raise from the Update handler, fail the workflow task and retry forever | The handler returns an apology, leaves state unchanged, and the session continues; integration test added |
| 14 | Review (evals) | Conversation and adversarial results were reported but not gated, so a failed case still passed CI | Both suites gated at 100%; gate tests prove each gate fails |
| 15 | Sensitive scan | Real brand names in the lexicon and test cases | Replaced with fictional names |
| 16 | Claim check | README claims stronger than evidence ("at most 2 model slots", "every pick right", "proves determinism") | Narrowed to what the reports and tests show |
| 17 | Independent falsifier | The schema did not set strict mode, so "IDs limited during generation" was not guaranteed | Strict tool use on every tool; schemas fitted to the strict subset; enum case normalized; schema test |
| 18 | Falsifier | The price filter missed "costs 499", "under 500", "a hundred bucks", "free with the plan" and euro signs, and the invariant used the same regex | New detector (money words, currency, unit-less numbers); separate eval detector; tests for each leak |
| 19 | Falsifier | In local mode the summary ran before the reply returned, contradicting the design | The local runner schedules the summary after returning, like the workflow |
| 20 | Falsifier | Only activity failures got the apology path; a data error would fail the workflow task | Data errors also return an apology; other errors fail the task by design, documented |
| 21 | Falsifier | Turn-ID idempotency broke across continue-as-new, since Temporal dedupes per run | The last 5 results are carried in state; integration test added |
| 22 | Falsifier | The codec docstring said redaction runs first, but the Update argument is recorded before redaction | Docstring corrected; the CLI redacts at the edge |
| 23 | Falsifier | CI could pass with every Temporal test skipped | CI sets REQUIRE_TEMPORAL=1, so a missing server fails the build |
| 24 | Falsifier | The harness never scored unlabelled fields, so a holdout turn that added "flagship" was invisible | `spurious_constraint_rate`, gated with an upper bound; it also found a dev bug ("budget $500" set the budget tier), fixed |
| 25 | Falsifier | Plan and product names too close to real ones | Renamed plans and three phone models |
| 26 | Second falsifier | Template picks returned fewer than the requested count when a requested accessory category had no candidate, which triggered a repair even offline | Empty slots filled from the pool; the pick count uses only categories that have candidates; a 3,000-case fuzz test |
| 27 | Review of a falsifier point | A summary that landed while a turn awaited activities was overwritten when the turn wrote back, in the workflow and the local runner | `carry_summary` keeps the newer summary; test |
| 28 | Second falsifier | Free-text answers (open questions) were not checked for invented model names | Sentences naming an uncarried model are dropped in the activity; new invariant over every reply |
| 29 | New test | The model-name check counted a leading "The" as part of the name, so "The Halo 16 is tough" would have failed validation and forced a repair on the Claude backend | Leading words stripped; one shared matcher; regression test |
| 30 | Second falsifier | The repeat invariant covered only 2 of 8 "show me others" turns; the slot invariant excluded repairs by construction | Repeat check on every such turn in every suite; a second slot invariant that includes the repair |
| 31 | Second falsifier | README wording: "after the session ends", "bound session lifetime", "one function", "Dev is 100%", "none is a real product", unqualified denominators | Reworded to what code and reports show; data README added |

## Not yet verified

* **Temporal integration tests** (`tests/test_workflow_temporal.py`, 11 tests: update-with-start, idempotent turn IDs within a run and across continue-as-new, worker restart, model outage, failed turn, summary after reply, validator, idle expiry, continue-as-new, replay). They need a Temporal dev server, which could not be downloaded in the build environment, so they skip there. Locally verified instead: the workflow loads in Temporal's sandbox (determinism and import rules), every SDK call was checked against the installed SDK's signatures, and the same pipeline passes all local suites. **The first CI run is their first real run.**
* **Claude backend quality and latency.** Schema building, strict-mode compatibility, enum normalization, parsing, error classification and the bounded tool loop are tested against a fake API. Real accuracy, latency, repair rate and cost need `make eval-claude`. A strict-mode schema the API rejects as too complex would show up there first.

## Open risks

| Risk | Likelihood | Impact | Mitigation in place | Next step |
|---|---|---|---|---|
| Lexicon gaps on real phrasing | High for rules | Wrong or missing features | Model call 1 in production; rules only as fallback | Shadow-compare model and rules on traffic |
| Enrichment rules wrong for a real catalog | Medium | Systematic ranking errors | Rules are explicit and tested | Spot-check enrichment against product pages |
| Workflow code change breaks running sessions | Low | Stuck sessions | Pure pipeline, sandbox check, replay test of a same-run history, `workflow.patched` plan | Replay saved histories from the previous release in CI |
| Model rate limits at peak | Medium | Slow turns | Activity concurrency cap; backoff; rules fallback | Separate task queue for model activities |
| Judge disagrees with people | Unknown | Wrong quality signal | Judge is optional and not a gate | Calibrate on 20 hand-scored items |
