# Design

## 1. Problem

A shopper chats with a retailer's assistant to choose a phone, an accessory or a mobile plan. They describe a need in their own words ("a durable phone with content restrictions for my child"), refine it ("only Android", "cheaper"), ask questions ("does the first one have wireless charging?"), and switch category ("a case for it"). The assistant answers each turn with two well-reasoned picks, or a short clarifying question, or a grounded answer.

### Requirements

| Type | Requirement | How it is met | How it is checked |
|---|---|---|---|
| Correctness | Never show a product that isn't in the catalog | IDs are enums in a strict tool schema, so the API enforces them during generation; validators recheck | Invariant gate: 0 violations |
| Correctness | Never state a wrong price | The model is told not to write prices; a detector rejects reasons with currency, money words or unit-less numbers; code inserts the live price | Invariant gates: shown price equals the live price; an independent detector finds no price-like text |
| Correctness | Every feature a reason cites is true of the product | Reasons list cited features; validators check them against the row and reject unknown model names | Invariant gate: 0 ungrounded cited features; the optional judge scores the rest of the text |
| Correctness | Respect explicit constraints | Hard filters; an explicit "no" is never relaxed | Oracle: picks meeting every hard constraint |
| Honesty | Say so when nothing matches | Relaxation is reported; an empty result names the blocking constraint | `honest_no_match` metric |
| Continuity | Follow-ups work; "show me others" never repeats | Structured preferences and shown IDs in durable state | Conversation suite, repeat invariant |
| Reliability | A worker restart or deploy loses nothing | Session state is Temporal workflow state | Temporal restart test; local JSON round trip on every turn |
| Reliability | A model outage degrades, not fails | Rules fallback for Understand; template picks for Pick | Outage tests (local and Temporal) |
| Latency | Two model calls on the recommendation critical path | Code routing, code retrieval, summary after reply | Invariant gate: no recommend turn over 2 model slots |
| Privacy | No personal data in prompts, logs or history | Redaction before the model; optional payload encryption | Adversarial PII cases check stored state |
| Safety | Injection can't change products, prices or tools | Closed outputs, read-only tools, message treated as data | Adversarial suite |

Out of scope: trade-ins, upgrade eligibility, billing, orders, accounts, home services, tablets and watches. These get a polite redirect.

## 2. Principles

1. **Code decides what code can decide.** If a decision has a fixed set of answers that depend only on data, it is a function, not a model call.
2. **The model understands and explains.** Everything else (routing, retrieval, pricing, validation, composition) is deterministic.
3. **Closed lists, with an exit.** Every label a model returns comes from an enum, and every enum has an escape value (`other`), so the model is never forced to mislabel.
4. **Constrain during generation, then verify.** Tools use strict mode, so the API enforces the schema (enums for labels and IDs) while the model generates. Strict mode drops numeric and length bounds and allows `minItems` of 0 or 1 only, so pick counts, lengths and word limits are enforced by validators in code.
5. **Show fewer, never pad.** If only one product meets every requirement, show one. Loosen only when nothing matches, and say what was loosened.
6. **Ask once, never nag.** One clarifying question per gap; after that, proceed with sensible defaults.
7. **Measure everything.** Every call records time, tokens and whether it used a model slot; the eval gate fails the build on any invariant breach.

## 3. Architecture

### Per-turn sequence (recommendation path)

| Step | Where | Model? | Output |
|---|---|---|---|
| 1. Sanitize | workflow (pure) | no | Redacted text; flags for PII, injection, truncation |
| 2. Understand | activity | **model call 1** | `Understanding`: intent, product type, features, use cases, budget, OS, brands, named IDs |
| 3. Route and merge preferences | workflow (pure) | no | Path, merged `Preferences`, IDs to exclude |
| 4. Retrieve | activity | no | Up to 8 candidates, relaxation report, blockers if empty |
| 5. Pick and explain | activity | **model call 2** | 2 picks with reasons and cited features |
| 6. Validate | workflow (pure) | no | Valid picks; one repair call if invalid; template picks if still invalid |
| 7. Live price | activity | no | Prices; budget rechecked; a pick that went over budget is replaced |
| 8. Compose reply | workflow (pure) | no | Reply text, products, flags |
| 9. Summary | activity, **after the reply** | yes, off path | Running summary of up to 200 words |

### Model calls per path

| Path | Model slots | Notes |
|---|---|---|
| recommend | 2 (3 only when a repair is needed) | Repair rate is reported by the eval |
| clarify, greeting, out of scope, fallback | 1 | Understand only |
| compare | 1 | Comparison table is built by code from catalog rows |
| product answer (feature asked) | 1 | Yes or no from the catalog row |
| product answer (open), open question | 1 + up to 3 | Bounded read-only tool loop with a time budget |

### Runtime-neutral pipeline

`pipeline.run_turn` is deterministic: no clock, no randomness, no I/O. Every side effect goes through a `TurnActivities` interface with two implementations:

* `_WorkflowActivities` in `workflow.py` calls durable Temporal activities;
* `DirectActivities` in `activities.py` calls the same activity methods in-process.

The eval harness therefore measures the exact routing, validation and composition code that runs in production, without a server.

## 4. Temporal mapping

| Concern | Choice | Why |
|---|---|---|
| Session | One workflow per session, ID `shop-{session_id}` | State is durable by construction; no cache to expire or warm |
| Turn | Workflow **Update** `send_message` | Synchronous request and response, durable, validated |
| First turn | **Update-with-start**, `USE_EXISTING` conflict policy | Lazily creates the session and answers in one round trip |
| Idempotency | Update ID = client turn ID, plus the last 5 results kept in workflow state | Temporal dedupes update IDs within a run; the stored results cover a retry that crosses continue-as-new |
| Input checks | Update **validator**: empty, over 4,000 characters, or after the session ends | Rejected updates never enter history; the pipeline truncates messages over 1,000 characters |
| Ordering | `asyncio.Lock` around the turn | Turns run one at a time, in arrival order |
| Summary | Main loop runs it after the Update returns | The shopper never waits for it; applied only if newer; kept if it lands while the next turn is running (`carry_summary`) |
| Expiry | `wait_condition` with an idle timeout | Durable timer replaces cache TTLs; after a session ends, update-with-start opens a new one |
| Long sessions | Continue-as-new after N turns or when suggested | Bounds history size; state is carried across |
| Model calls | Activities, 15 s start-to-close, 3 attempts, backoff, `ModelConfigError` non-retryable | One retry loop: SDK retries are off |
| Code steps | Activities, 3 s, 3 attempts | Retrieval and pricing are cheap and idempotent |
| Degradation | Activity failure maps to `ActivityFailed`; pipeline falls back | Rules Understand; template picks |
| Data | Pydantic data converter | One model definition for API, history and evals |
| Privacy | Optional AES-GCM payload codec; redaction at the client edge | The Update argument is recorded as sent, before workflow-side redaction; the codec encrypts payload data, not metadata or IDs |
| Determinism | Sandboxed workflow; pure pipeline; sandbox check in unit tests; replay test in CI | Safe deploys of workflow code |
| Failed turn | Activity failures and data errors (`ValueError`, `KeyError`, `IndexError`, `TypeError`, `AssertionError`) return an apology; state is unchanged | Other exceptions fail the workflow task on purpose: Temporal retries the task until a fix is deployed, then the session resumes |
| Payload size | Each turn stores its result and activity inputs (8 candidate rows) in history, a few KB | Bounded by continue-as-new every 40 turns |

**Versioning plan.** Routing and composition run inside the workflow, so changing them changes workflow code. Changes that alter the sequence of activity calls are guarded with `workflow.patched("change-id")` until old sessions drain (idle timeout is 30 minutes, so drain is fast). Prompt and model changes live in activities and need no patch, but they must pass the eval gate.

**Scaling.** Workers are stateless and horizontally scalable on one task queue. Activity concurrency is capped (`SHOPASSIST_MAX_ACTIVITIES`) to respect model rate limits; a separate task queue for model activities is the next step if model and code activities need independent scaling.

## 5. State

```
SessionState
  preferences            structured: product type, must-have and nice-to-have features, use cases,
                         tiers, budget, OS, brands in and out, accessory categories, phone it is for,
                         lines, data need, plan perks
  shown_ids              every product shown this session ("show me others" never repeats)
  last_recommended_*     IDs, names and live prices of the last picks ("the first one", "cheaper")
  clarified              questions already asked (ask once)
  recent_messages        last 6, redacted
  summary, summary_turn  running summary, applied only when newer
```

State is bounded and structured. Follow-ups are resolved from `preferences`, not from re-reading the transcript, so they are deterministic and testable. The summary is context for the model, not the source of truth.

## 6. Recommendation engine

**Offline enrichment** (`enrich.py`). Raw specs become 18 feature strengths from 0 to 1, by plain rules (for example, drop rating and water rating map to `rugged`). Done once per catalog build, so no turn asks a model "is this phone good for kids?". The CI job rebuilds the catalog and fails if it differs.

**Hard filters.** Product type, OS, excluded brands, included brands, tier, live price within budget, every must-have feature. Accessories: category and compatibility with the phone. Plans: lines, data level, perks, monthly total.

**Relaxation ladder.** Only when nothing passes: tier, then included brand, then one must-have (if there are two or more), then budget plus 15%. **OS and excluded brands are never relaxed.** Every relaxation is reported in the reply.

**Empty-state diagnosis.** When even the ladder finds nothing, the ranker tests removing each constraint and reports which one blocks: "I can go without a stylus (6 options), or drop iOS (3 options)."

**Scoring.**

```
score = 0.70 x relevance + 0.12 x rating + 0.05 x recency + value
relevance = explicit-feature fit (must-have weight 1.0, nice-to-have 0.7)
            blended with use-case fit (weighted features implied by kids, seniors, creators, gamers, travel)
value     = 0.13 x cheapness when price-sensitive (kids, seniors, budget tier)
            0.04 x cheapness when only a budget cap was given
```

**Diversity.** Maximal marginal relevance (lambda 0.8) over feature overlap and brand, so the 8 candidates are not one brand's lineup.

**Picking.** The model chooses 2 of the 8 and writes reasons. Accessories with several requested categories get one pick per category.

**Why not embeddings.** The catalog is records and the queries are constraints ("under $400, Android, rugged"). Structured filters are exact, explainable and testable; vectors add recall on vague language at the cost of violating hard constraints. Vague language is handled by Understand, which maps it onto the closed feature list.

## 7. Fallback ladder

| Situation | What happens | Model? |
|---|---|---|
| Fits no known intent | `other`; a helpful fallback reply; logged | Understand only |
| Key preference missing | One clarifying question, once | no extra call |
| Out of scope | Polite redirect to a specialist | no extra call |
| Names a model we don't carry | "I can't find that model" plus an offer; never a recommendation | no extra call |
| Nothing matches | Report the blocking constraint and offer the trade | no extra call |
| Open question | Bounded tool loop: read-only tools, at most 3 steps, a time budget | yes, bounded |
| Understand fails after retries | Rules understander | no |
| Picks invalid | One repair call with the validator's errors, then template picks | one extra at most |
| Price changed over budget since retrieval | Replace that pick from remaining candidates | no |
| Summary fails | Keep the previous summary; the turn already succeeded | no |

Every fallback is recorded in `TurnResult.fallbacks`, so its rate is a metric, not a guess.

## 8. Security and privacy

* **Prompt injection.** The shopper's message is wrapped as data. Outputs are closed: labels and IDs are enums, prices come from code, and tools are read-only. An injected instruction can at worst change which of the real candidates is picked. Suspected injections are flagged for monitoring, not blocked, to avoid false refusals.
* **PII.** Emails, phone numbers, card-like and ID-like numbers are redacted before the model, workflow state and activity inputs see them. The raw message is the Update's argument and is recorded as sent, so clients redact at the edge (the CLI does) and the codec can encrypt payload data.
* **Least privilege.** The model has no write tools. The open-question loop can only search guides and read product rows.
* **Secrets.** Only from environment variables; `.env` is ignored; CI runs a secret scan (gitleaks).
* **Abuse and cost.** Message length is capped twice (validator and sanitizer). The open-question loop has a step cap and a time budget. Activity concurrency is capped.

## 9. Failure modes

| Failure | Effect without control | Control | Evidence |
|---|---|---|---|
| Model invents a product | Shopper sees something we don't sell | Strict-schema enum IDs, validator, model-name check on free-text answers, invariant gates | `invented_product = 0`, `unknown_model_in_reply = 0` |
| Model states a price | Stale or wrong price | Instruction, price detector in the validator, live price in code, independent detector in the eval | `price_mismatch = 0`, `price_text_in_reason = 0` |
| Model cites a missing feature | False claim | `cited_features` checked against the row | `ungrounded_reason = 0` |
| Forced label | Wrong path | `other` exists; router has a fallback path | Path accuracy, fallback rate |
| Over-constrained ask | Empty or padded results | Ladder, no padding, diagnosis | `honest_no_match = 100%` |
| Follow-up loses context | Repeats, resets | Structured state, merge rules | Conversation suite |
| Worker crash mid-session | Lost session | Workflow state | Temporal restart test |
| Model outage | Hard failure | Rules fallback, retries, non-retryable config errors | Outage tests |
| Retry storm | Latency blowup | SDK retries off; bounded activity retries | Retry policy in code |
| History growth | Slow replay, cost | Continue-as-new, bounded state | Continue-as-new test |
| Non-deterministic workflow change | Stuck sessions after deploy | Pure pipeline, sandbox, replay test, `patched` | Replay test |
| PII in history | Privacy exposure | Redaction, payload encryption | Adversarial PII cases |

## 10. Latency and cost

Recommendation turn: two model calls plus a few milliseconds of code (the eval measures code paths at p95 under 3 ms in-process) plus Temporal scheduling overhead per activity. Prompt caching covers the stable system prompt, including the catalog listing for Understand. The candidate rows go only to the Pick call, and the summary goes only where needed. Run `make eval-claude` to measure p50 and p95 per path, tokens and cache reads with real models. No latency or cost figure for the Claude backend is claimed here until that run exists.

## 11. Decisions

| Decision | Chosen | Rejected | Reason |
|---|---|---|---|
| Orchestration | Fixed workflow, code router | Supervisor agent graph | The paths are known; a model choosing among fixed names adds latency and failure modes |
| Session state | Temporal workflow | Process memory plus a cache | Durability, idempotency, timers and visibility come with the runtime |
| Retrieval | Structured filters plus scoring | Embeddings | Catalog is records; constraints must hold exactly |
| Structured output | Forced tool use, strict mode, enum schema | Free JSON plus parsing | The API enforces labels and IDs during generation; enum case is normalized in code |
| Prices | Inserted by code from a live service | Written by the model | The model can't know today's price |
| Summary | After the reply | Before the reply | It never changes the current answer |
| Degradation | Rules understander and template picks | Error to the shopper | A worse answer beats no answer for shopping |
| Turn API | Update (with start) | Signal plus query polling | One durable round trip with a result and a validator |

## 12. Next

* Run the Claude backend through the eval gate and publish the report.
* Shadow mode: run Claude Understand next to the rules backend on live traffic and log disagreements.
* Calibrate the LLM judge against 20 hand-scored items before using it as a gate.
* Separate task queues for model and code activities; per-tenant rate limits.
* An online metric (add-to-cart from shown picks) through an A/B split, with the offline suite as the pre-release gate.
