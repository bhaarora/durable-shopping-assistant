# Durable Shopping Assistant

A conversational recommender for phones, accessories and mobile plans, built as a **Temporal workflow** with **two model calls on the critical path** of a recommendation turn. Code routes, retrieves, validates and prices. The model does the two jobs code can't: understand the shopper, and explain the pick.

```
shopper message
   │
   ▼
[Update] ──► Model call 1: Understand ──► Code: route ──► Code: retrieve 8 candidates
              (strict schema, closed lists)                  (filters, relaxation, diversity)
                                                                   │
reply ◄── Code: live price ◄── Code: validators ◄── Model call 2: pick 2 and explain
   │                                                  (strict schema, IDs limited to the 8)
   ▼
Summary runs after the reply. Session state is durable workflow state.
```

## Why this design

Multi-agent supervisor graphs are a common first design for assistants like this. Each turn, a supervisor model decides which agent runs next, and agents decide which tools to call. When I traced a supervisor-based version of this assistant, most of those decisions had **fixed answers**. A model call that can only return one of a few names is an if-statement that costs a round trip.

This repo is a clean-room rebuild of that kind of system, using today's patterns:

| Job | Supervisor-style design (as I traced it in an earlier build) | This design |
|---|---|---|
| Decide what runs next | A supervisor model call | `router.py`: plain code, no model |
| Find candidates | A model picks tools in a fixed order | `ranker.py`: filters, a relaxation ladder, diversity, no model |
| Understand the shopper | Several extraction calls | **Model call 1**, one strict-schema call with enums |
| Pick and explain | A recommender call | **Model call 2**, strict schema limits IDs to the candidates |
| Never show an invented product | An auditor model call | Strict schema during generation, code validators, and a model-name check on free-text answers |
| Price | Model text | Code inserts the live price; validators reject price text in reasons |
| Remember the session | Process memory plus a cache | Temporal workflow state, which survives worker restarts |
| Summarize | Before the reply | After the reply, off the critical path |

## Results

Measured with the offline `rules` backend (`python -m evals.run`). The Claude backend runs the same suite with `make eval-claude`. Its targets are in [`evals/thresholds.yaml`](evals/thresholds.yaml), and it **has not been measured yet in this repo**.

| | Dev | Holdout |
|---|---|---|
| Intent accuracy (all turns) | 100% [95%, 100%], n=69 | 97.2% [86%, 100%], n=36 |
| Route accuracy (all turns) | 100%, n=69 | 94.4%, n=36 |
| Feature extraction precision / recall | 1.00 / 1.00 | 1.00 / 0.71 |
| Turns that add an unstated hard constraint (tier, OS, budget, brand, category, lines, data, perks) | 0%, n=47 | 8%, n=25 |
| Picks meeting every hard constraint (recommendation turns that have a match and that the system routed to recommend) | 1.00, n=43 | 0.94, n=23 |
| nDCG of picks (same turns) | 0.99 | 0.90 |
| **Ranker alone, given gold understanding** | **picks 1.00, nDCG@8 0.99, n=43** | **picks 1.00, nDCG@8 0.99, n=24** |

Nine invariants are checked on all 154 eval turns (single turns, 12 multi-turn conversations, 18 adversarial cases, one simulated restart). 100 of those turns returned products, 189 products in all.

* **0** products shown that are not in the catalog or not among the turn's candidates, and **0** replies on any path that name a model the catalog doesn't carry (unless the shopper typed it).
* **0** shown prices that differ from the live price service.
* **0** cited features that the product lacks, and **0** reasons with price-like text (checked by a detector written separately from the production filter).
* **0** repeats across the 8 "show me others" turns, checked on every such turn in every suite.
* Every recommendation turn in the eval used at most **2 model slots** on the first attempt (1 when nothing matches), with at most one repair call allowed on top. The rules picker passed validation on every eval turn and on 3,000 fuzzed preference sets, so the repair rate here is 0%. The Claude run will report the real rate.

**What the numbers say:** the ranker is not the bottleneck. Given correct understanding, every pick meets every hard constraint on both splits. Every holdout miss is an understanding miss of one of three kinds: a reworded phrase the lexicon lacks ("keeps dropping things", "always on the road"), a constraint the shopper didn't state ("best" read as flagship, "nothing from Ember" read as Ember), or a sentence structure ("X or Y?"). That is the job model call 1 is there to do, and why everything else stays in code. The Claude run will show how much of the gap it closes. Dev scores are near perfect because the lexicon was tuned on dev. Read the holdout column. Full report: [`evals/reports/rules.md`](evals/reports/rules.md). Method: [`docs/EVALS.md`](docs/EVALS.md).

## Quickstart

```bash
pip install -e ".[dev]"

make chat            # in-process, no server, no API key (rules backend)
make test            # unit, pipeline, backend and Temporal tests (Temporal tests skip if no dev server can start)
make eval            # eval suite with CI gates
```

With Temporal ([install the CLI](https://docs.temporal.io/cli)):

```bash
temporal server start-dev                # terminal 1, UI at http://localhost:8233
python -m shopassist.worker              # terminal 2
python -m shopassist.cli --temporal -v   # terminal 3
```

With Claude: copy `.env.example` to `.env`, set `SHOPASSIST_BACKEND=claude` and `ANTHROPIC_API_KEY`, then run the same commands.

```
you> I need a durable phone with content restriction features for my child.
assistant> Here are two phone picks for a child, with a drop-tested, rugged build and built-in parental controls:
1. Cobalt Trek R3 ($429): Has a drop-tested, rugged build and built-in parental controls.
2. Lumen Junior ($149): Has a drop-tested, rugged build and built-in parental controls.
  [path=recommend intent=recommend model_slots=2 fallbacks=- flags=-]
you> iOS phone with a stylus
assistant> Nothing in the catalog has all of that together. I can go without a built-in stylus (6 options),
or drop the iOS requirement (3 options). Which would you prefer?
```

## Temporal patterns used

* **One workflow per session.** Preferences, products shown and the summary are workflow state. No session store.
* **Update-with-start.** The first message creates the session and gets its answer in one round trip.
* **Idempotent turns.** The client's turn ID is the update ID. Temporal dedupes it within a run, and the workflow keeps the last five results across continue-as-new, so a retried request for a completed turn gets the stored answer. A turn that failed runs again on retry.
* **Update validators.** While a session is open, empty messages and messages over 4,000 characters are rejected before they enter history. Messages over 1,000 characters are truncated. Once a session has ended, the next message starts a new session.
* **Activities with typed retries.** Model calls retry with backoff, config errors are non-retryable, and SDK retries are off, so there is one retry loop.
* **Degrade, don't fail.** If Understand fails after retries, the rules backend takes over. If picks fail validation twice, deterministic picks take over. If an activity or a data error still stops the turn, the shopper gets an apology and the session stays alive. Other errors fail the workflow task on purpose, so a code bug surfaces and the session resumes after a fixed deploy.
* **Summary after the reply**, from the workflow's main loop. A summary that lands while the next turn is running is kept when that turn writes its state back.
* **Idle timer and continue-as-new** bound idle time and history size.
* **Replay test in CI** replays a history recorded in the same run, and CI fails if the Temporal dev server can't start. A sandbox load check also runs in the unit tests. Replaying saved histories from the previous release is the next step, to catch non-determinism a code change introduces.
* **Optional AES-GCM payload codec** encrypts payload data before it leaves the worker or client. The CLI also redacts personal data before sending, because the Update argument is recorded as sent.

## Repository map

```
src/shopassist/
  workflow.py      Temporal workflow: session state, Update handler, summary loop, idle expiry
  pipeline.py      one turn, runtime-neutral: the same code runs in the workflow and in evals
  router.py        code routing and preference merging (replaces supervisor calls)
  ranker.py        filters, relaxation ladder, scoring, MMR diversity, empty-state diagnosis
  guardrails.py    PII redaction, injection flags, pick validators, price detector
  activities.py    every side effect: model calls, retrieval, live price
  backends/        claude.py (strict tool use, prompt caching), rules.py (offline floor and fallback)
  enrich.py        offline: raw specs to feature strengths
  data/            synthetic catalog, live price drift, buying guides
evals/             datasets, oracle, metrics, runner, gates, optional LLM judge
tests/             unit, pipeline, Claude backend (fake API), Temporal integration
docs/              DESIGN.md, EVALS.md, DESIGN_REVIEW.md
```

## Docs

* [Design](docs/DESIGN.md): requirements, architecture, Temporal mapping, ranking, fallbacks, security, decisions
* [Evaluation](docs/EVALS.md): datasets, labeling guide, oracle, metrics, gates, limitations
* [Design review](docs/DESIGN_REVIEW.md): scorecard, issues found and fixed, what is not yet verified

## Built with Claude

Architecture, requirements and evaluation criteria by Bharat Arora. Code, tests and documentation were written with Claude (Anthropic) as an AI pair programmer, then reviewed by the author.

## Notes

Every brand, product, price, plan and buying guide was invented for this repo (see [`src/shopassist/data/README.md`](src/shopassist/data/README.md)). Names follow common industry naming styles. They were checked against major phone brands and carriers, but no trademark search was done. No retailer, carrier or customer data is used.
