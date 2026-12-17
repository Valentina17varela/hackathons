# Are the Campaigns Working? — Campaign-Allocation Agent

**HackerRank Orchestrate · December 2026**

![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![Output](https://img.shields.io/badge/output.csv-500%20rows-informational)
![Samples](https://img.shields.io/badge/sample%20allocations-37%2F37-success)
![Evaluator](https://img.shields.io/badge/independent%20evaluator-500%20PASS-success)
![Model calls](https://img.shields.io/badge/model%20calls-0-lightgrey)

> One ad gets the most clicks. Another brings in more fulfilled orders. The latest results from a third market are still coming in. The client wants to know where the next dollar should go. This project answers that from evidence available at the decision date, and leaves the money unspent when the evidence does not support spending it.

<p align="center">
  <img src="../assets/hackerrank-orchestrate-december26-badge.gif" alt="HackerRank Orchestrate December 2026 badge" width="320">
</p>

> **Results: pending.** Final scores had not been published when this README was written. They will be added in [Results](#7-results--judge-feedback) once available.

---

## The problem

A marketing agency manages **30 client campaigns**. Each campaign has several ads, and each ad can have different versions of its copy, image or video. Every client has:

- a **fixed budget** to place next week,
- a **primary result to improve** (cheaper fulfilled orders, more confirmed outcomes, or more net value),
- a **secondary metric with a limit to protect** (for example, uninstalls at or below 10%, or cancellations at or below 8%),
- and a **decision date** (`as_of`): only evidence published by that date may be used.

For each of **500 scored requests** in `dataset/marketing_requests.csv`, the agent must write one plan row to `output.csv`: which ads to fund, in which market and placement, and how much, plus the evidence it relied on, the metrics behind the decision, an A/B comparison when one matters, an optional creative idea, and a short explanation. It must respect eligibility, spend caps, the budget and the secondary limit, and **leave budget unallocated** when the evidence does not support spending it.

| Objective | Requests | Rule used to rank the candidates that pass |
|---|---|---|
| `cost_per_outcome` | 418 | lowest cost per confirmed outcome |
| `net_value` | 52 | highest net value per dollar spent |
| `max_confirmed_outcomes` | 30 | most confirmed outcomes, then per dollar |

The evidence is spread over eight SQLite databases (scopes, ad limits, ads, deliveries, outcome reports, secondary-metric reports, A/B tests, video segment metrics), campaign briefs and creative media. Full specification: [problem_statement.md](problem_statement.md).

## What the agent does

For every request, the agent:

1. reads the budget, objective, `as_of`, secondary limit and the question text (which can add blocks, shared caps, contributions or ranking wording);
2. keeps **only evidence dated at or before `as_of`**, and only limits that are already in effect;
3. builds one candidate per *(ad, eligible market)* and pools repeated deliveries of the same pair;
4. computes the primary and secondary metrics with **exact arithmetic** (`Fraction` / `Decimal`, never floats);
5. drops candidates that break the secondary limit (inclusive comparison) or whose evidence is pending or zero;
6. ranks the survivors by the objective and funds each for `min(market cap left, ad cap, budget left)`;
7. attaches the A/B comparison, a creative recommendation when the evidence supports one, the evidence ids and a plain-English rationale;
8. validates the row against the output contract before writing it.

### Highlights

- **Deterministic and verifiable.** The submitted run made **zero model calls**. Every number comes from exact arithmetic over the SQLite data and every judgment call from explicit rules, so the same inputs always produce the same CSV (verified by SHA-256 across runs).
- **One cutoff, one place.** `as_of` is applied in exactly one module (`data_access.py`, the only module in `agent/` that opens SQLite). No decision module can see post-cutoff evidence.
- **The limit is a filter, not a tie-breaker.** The cheapest ad is not funded if it breaks the client's protected metric.
- **Pending is not zero.** An unsettled secondary or a pending/zero primary count is never funded.
- **Independent evaluator.** A second program re-derives every case from the databases without importing the decision modules, and checks evidence, metrics, caps, ranking and comparisons.
- **Fail closed.** When the agent cannot resolve a request with certainty (for example, two independent extractions of a number in the question text disagree), it returns the full budget unallocated and says the request was not analyzed.

---

## Table of Contents

1. [Architecture & Design (SDD)](#1-architecture--design-sdd)
2. [Project Structure](#2-project-structure)
3. [How It Works](#3-how-it-works)
4. [Setup & Quick Start](#4-setup--quick-start)
5. [Evaluation & Performance](#5-evaluation--performance)
6. [Known Limitations](#6-known-limitations)
7. [Results & Judge Feedback](#7-results--judge-feedback)
8. [Packaging & Submission](#8-packaging--submission)

---

## 1. Architecture & Design (SDD)

The solution was built with **Specification-Driven Development**. [docs/decisions.md](docs/decisions.md) is the specification: a rules table (D1 to D39), the requirements (functional, non-functional and constraints), 20 machine-checkable output-contract checks (C01 to C20), and a list of known limitations. [docs/data_guide.md](docs/data_guide.md) describes the tables, joins, question families and worked examples. Each module was implemented against those rules and checked against the 37 public samples before the next stage was built on top of it.

```mermaid
flowchart LR
  Q[question_parse.py<br/>prose numbers, modes] --> A
  D[data_access.py<br/>as_of cutoff, read-only SQLite] --> S[snapshots.py<br/>usable outcome rows]
  S --> P[placements.py<br/>candidates, pooling, caps]
  P --> M[metrics.py<br/>exact arithmetic]
  M --> A[allocate.py<br/>filter, rank, size]
  A --> C[comparisons.py<br/>A/B analysis]
  A --> R[creative.py<br/>creative ideas]
  C --> K[contract.py]
  R --> K
  K --> O[main.py → output.csv]
  F[fallbacks.py<br/>fail-closed row] -.-> O
  O --> V[validate_output.py<br/>C01-C20]
  O --> E[evaluation/<br/>independent re-derivation]
```

### Design principles enforced across modules

- the cutoff is applied once, in `data_access.py`, and nowhere else;
- money and rates use `Fraction` / `Decimal`; display rounding happens only when writing the CSV;
- identifiers and numbers are never invented: if a number in the question text cannot be extracted by two independent paths that agree, the case falls back instead of guessing;
- ordering and JSON serialization are deterministic (natural ad-id order, sorted keys), so two runs are byte-identical;
- `output.csv` is only ever written by the pipeline, never edited by hand.

---

## 2. Project Structure

```text
code/
├── main.py                  # CLI entry point: runs every request and writes output.csv
├── validate_output.py       # Output-contract validator (checks C01-C20)
├── requirements.txt         # pytest (the only dependency)
├── README.md                # Solution README: setup, run, determinism, traces
├── agent/
│   ├── data_access.py       # The only module that opens SQLite; applies as_of to every query
│   ├── snapshots.py         # Picks the usable outcome / secondary row; status mapping
│   ├── metrics.py           # Exact rates, cost per outcome, net value, floor projections
│   ├── placements.py        # (ad, market) candidates, pooling of deliveries, ad and market caps
│   ├── question_parse.py    # Two-path extraction of numbers and modes from the question text
│   ├── allocate.py          # Filter, ranking and sizing; blocks, reservations, shared caps
│   ├── comparisons.py       # Analyzed and proposed A/B comparisons
│   ├── creative.py          # Creative recommendations from catalog rules, segments and peers
│   ├── contract.py          # Row assembly, ordering, compact JSON, CSV writing
│   └── fallbacks.py         # Unsupported-family detection and the fail-closed row
├── evaluation/
│   ├── main.py              # Evaluator CLI; writes one verdict per request
│   ├── independent.py       # Independent re-derivation (imports only data_access)
│   ├── evaluation.md        # Generated: 500 verdicts with reasons
│   └── usage_report.md      # Model calls, tokens and cost (zero for this run)
├── tools/
│   ├── compare_samples.py   # Replays the 37 samples and compares them as sets
│   ├── make_traces.py       # Writes one trace per request under code/traces/
│   └── package.py           # Builds and verifies code.zip and chat_transcript.zip
├── traces/                  # 500 per-request traces
└── tests/                   # 201 tests, table-driven from real case ids
docs/
├── decisions.md             # The specification: rules, requirements, limitations
├── data_guide.md            # Tables, joins, question families, worked examples
└── sample_diffs.md          # Sizing study and differences against the samples
```

| Module | What it does |
|---|---|
| [code/agent/data_access.py](code/agent/data_access.py) | Read-only access to the eight databases. Every dated method requires `as_of`; a limit counts only if both `reported_on` and `effective_on` are at or before it. |
| [code/agent/snapshots.py](code/agent/snapshots.py) | Chooses the usable outcome and secondary rows. Final, signed or reconciled rows win; dashboard, operational, provisional, placeholder and planning rows never count. |
| [code/agent/placements.py](code/agent/placements.py) | One candidate per eligible (ad, market). Deliveries of the same pair are pooled by summing spend, outcomes, numerators and denominators. |
| [code/agent/allocate.py](code/agent/allocate.py) | Applies the secondary filter, ranks per objective, and sizes each allocation by the tightest of the market cap, the ad cap and the remaining budget. |
| [code/agent/question_parse.py](code/agent/question_parse.py) | Extracts what the question text adds, using two independent paths per number: indivisible blocks, full-budget reservations, shared caps, per-unit contributions, ranking wording. |
| [code/agent/comparisons.py](code/agent/comparisons.py) | Emits an analyzed comparison when a recorded A/B test has a delivery in an eligible market reported by `as_of`, and a proposed test when the question asks for one. |
| [code/agent/creative.py](code/agent/creative.py) | Creative recommendations from catalog and placement rules, video segment metrics and peer ads. |
| [code/validate_output.py](code/validate_output.py) | Checks the CSV against the output contract: header, 500 unique rows, compact JSON, exact budget reconciliation, evidence dated at or before `as_of`. |

---

## 3. How It Works

### 3.1 The evidence cutoff

A record counts only if its `reported_on`, `effective_on` or `delivery_date` is at or before the request's `as_of` (inclusive). A spend limit must also be in effect by then, and the latest limit in effect wins; limits are never summed. This is enforced in `data_access.py` and re-derived independently by the evaluator.

Example, `case_01` (`as_of` 2026-06-05): a report on the Seattle text ad's uninstalls is dated **2026-06-08**. If the agent could see it, that ad would look perfect (0 of 28). The agent never receives it and treats the result as pending.

### 3.2 Candidates and metrics

Each candidate is an *(ad, market)* pair. Metrics use exact arithmetic: cost per outcome is spend divided by confirmed outcomes, and the secondary rate is numerator over denominator, compared to the limit with an inclusive operator. Floors and projections use `Fraction`, so a value like 28.998 floors to 28 without floating-point error.

### 3.3 Filter, rank, size

The secondary limit is a **filter**, applied before ranking.

Worked example, `case_01` (budget $180, `cost_per_outcome`, uninstalls ≤ 10%):

| Ad | Market | Cost per order | Uninstalls | Outcome |
|---|---|---|---|---|
| ad_13 (video) | Seattle | $6.00 | 1/30 = 3.33% | passes, ranked 1st |
| ad_13 (video) | Boston | $6.00 | 3/25 = 12% | fails the 10% limit |
| ad_12 (text) | Boston | $9.00 | 1/25 = 4% | passes, ranked 2nd |
| ad_12 (text) | Seattle | $10.00 | pending | not funded |

Sizing: Seattle gets `min(market cap 110, budget 180) = 110`; Boston gets `min(ad cap 55, market cap 70, budget left 70) = 55`. The remaining **$15 stays unallocated**.

### 3.4 What the question text can change

Some questions add rules that the databases do not hold. Each is extracted by two independent regex paths; if they disagree, the case falls back.

| Family | Example rule | Handling |
|---|---|---|
| Indivisible blocks | "Book at most one complete block; it cannot be prorated" | all-or-nothing booking, at most one |
| Full-budget reservations | "Choose the better economic booking" | net = floor(projected outcomes) × (contribution − incentive) − price, positive net only |
| Shared caps | "The shared cap covers ad_135 and ad_136 together" | latest dated cap in effect at `as_of`, filled in rank order |
| Contributions in the text | "Value each product by its signed contribution" | per-ad value replaces the missing value column |
| Fixed booking options | "Three fixed options, cannot be prorated" | feasibility per option, best feasible one booked |
| Ranking wording | "Report ranks ads by …" | default ranking unless the wording truly overrides it |

Worked example, `case_59` (budget $135, `net_value`, cancellations ≤ 8%): `ad_101` projects `floor(135 × 160 / 1024.2) = 21` orders, net `21 × (9.20 − 0.55) − 135 = $46.65`; `ad_102` projects `floor(135 × 220 / 1024.2) = 28` (28.998 floors down), net `28 × (6.30 − 0.55) − 135 = $26.00`. Both pass the limit; `ad_101` is booked for the full $135.

### 3.5 Comparisons and creative recommendations

When a recorded A/B test has a delivery in an eligible market reported by `as_of`, the row carries an `analyzed` comparison with both arms' numbers. A pending arm is reported but never funded. A `proposed` test is added only when the question asks for one, with test costs only when the question states prices, and `fits_deadline` only when the question states a result date. Creative recommendations come from catalog and placement rules, video segment metrics (with timestamps) and peer ads (used as ideas to test, never as a benchmark).

### 3.6 Fail-closed fallback

If a request cannot be resolved with certainty, the row has no allocations, the full budget unallocated, empty arrays in the other JSON columns and a rationale saying the request was not analyzed. The row is still valid. In the final run no request needed it, and it stays active as a safety net.

### 3.7 Output contract

`output.csv` has one row per request with the columns `case_id`, `allocations_json`, `unallocated_budget_usd`, `decision_metrics_json`, `creative_recommendations_json`, `comparisons_json`, `evidence_refs_json` and `rationale`. JSON cells are compact arrays; unknown values are `null` and measured zeros are `0`. For every row, allocations plus unallocated budget equal the request budget exactly.

---

## 4. Setup & Quick Start

### Requirements

- **Python 3.9+** (developed and tested on 3.9.6). Standard library only for the agent itself.
- **`pytest`** for the test suite (the only dependency).
- No API key and no network access: the agent makes no model calls.

### 1. Clone and enter the project

```bash
git clone https://github.com/Valentina17varela/hackathons.git
cd hackathons/hackerrank-orchestrate-december26
python3 -m venv .venv && source .venv/bin/activate
pip install -r code/requirements.txt
```

The dataset is under `dataset/`.

### 2. Reproduce `output.csv`

```bash
python code/main.py --requests dataset/marketing_requests.csv --out output.csv --dataset dataset
```

### 3. Validate, evaluate, test

```bash
# contract validator (C01-C20)
python code/validate_output.py --output output.csv --requests dataset/marketing_requests.csv --check-order

# independent evaluator: one verdict per request
python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv --out code/evaluation/evaluation.md

# replay the 37 public samples and compare them
python code/main.py --requests dataset/sample_marketing_requests.csv --out /tmp/sample_run.csv --dataset dataset
python code/tools/compare_samples.py --ours /tmp/sample_run.csv

# tests
python -m pytest code/tests -q
```

### 4. Check determinism

```bash
python code/main.py --requests dataset/marketing_requests.csv --out a.csv --dataset dataset
python code/main.py --requests dataset/marketing_requests.csv --out b.csv --dataset dataset
shasum -a 256 a.csv b.csv      # Linux: sha256sum
```

Both hashes must match the submitted `output.csv`.

---

## 5. Evaluation & Performance

### What the evaluator checks

[code/evaluation/independent.py](code/evaluation/independent.py) re-derives every request from the databases **without importing the decision modules** (it shares only the read-only data access) and compares the result with the agent's row:

| Axis | Checks |
|---|---|
| Evidence | evidence ids exist and are dated at or before `as_of`; limits in effect at the cutoff |
| Reasoning | each primary and secondary value, status and `meets_limit` recomputed with exact fractions; shared-cap, block, reservation and contribution rules re-derived with its own extraction |
| Decision | funded set and amounts equal the expected ranking and sizing; budget reconciles exactly; eligibility, market caps and ad caps hold |
| Comparisons | analyzed comparisons recompute their arms and findings from the raw A/B rows; creative items cite funded or eligible ads and valid sources |

### Results

| Check | Result |
|---|---|
| Independent evaluator on the 500 requests | **500 PASS, 0 FAIL, 0 SKIPPED** |
| Output-contract validator (C01-C20) | passes on `output.csv` |
| 37 public samples: allocations, unallocated budget, metrics | **37/37** |
| 37 public samples: comparisons and creative columns | 36/37 (differences are in free-text wording) |
| Test suite | 201 passed |
| Determinism | two full runs give the same SHA-256; the packaged `code.zip` extracts and regenerates a byte-identical CSV |

The pipeline was developed against the 37 samples, so these sample numbers are optimistic. The families that have no worked sample (blocks, reservations, contributions, shared caps) are covered by hand-derived test cases and by the independent evaluator.

### Output coverage

- 500 rows: 498 with money allocated, 2 where the evidence supports no spending.
- 146 rows carry a comparison and 87 carry a creative recommendation.
- Fail-closed fallback rows in the final run: 0.

### Model usage

**Zero model calls, zero tokens, $0.** See [code/evaluation/usage_report.md](code/evaluation/usage_report.md).

### Per-request traces

`code/traces/<case_id>.json` (500 files) records the family, objective, evidence ids, ranking order, funded placements and rejection reasons, so any decision can be followed from evidence to row. Verdicts for all 500 requests: [code/evaluation/evaluation.md](code/evaluation/evaluation.md).

---

## 6. Known Limitations

- **Families without a worked sample.** Blocks, reservations, contributions in the question text and shared caps have no reference answer. They rest on hand-derived cases and on an evaluator written with the same understanding of the wording, so a shared misreading would not be caught.
- **One reading of "each option at most once".** In `case_293` the question lets standalone options be bought together, and the combined Seattle video plus Boston text options hit exactly 10% uninstalls (inclusive) with more orders than the booked bundle. The agent books at most one option. A fail-closed rule for this wording is the safer choice.
- **Secondary windows (D37).** A secondary report with a different `window_days` is used as the latest row, because the contract does not forbid it and the samples fund such rows. If a scorer intended a reference-window rule, the affected rows (about 8 requests) would change.
- **Empty market caps.** A market with no spend cap is treated as having no cap (D12), an assumption the data does not settle.
- **No visual inspection.** The agent does not look at images or video frames. Artwork recommendations restate the placement requirement from the limits table and ask the client to check the creative; the CSV does not mark them as unverified, which would be a clear improvement. Video-opening ideas rest on real segment metrics, but they are single-cut correlations to test, not conclusions.
- **Text extraction risk.** One mis-extracted amount in a question can flip a decision. Two independent paths plus the independent evaluator reduce this, but not a misreading shared by all of them.
- **Window mismatch is silent.** The output does not flag when a row's window differs from the one a limit is defined on.

Full list (L1 to L12) and the reasoning behind each decision: [docs/decisions.md](docs/decisions.md).

---

## 7. Results & Judge Feedback

**Status: pending.** This section will be filled in when HackerRank publishes the final scores and the judges' feedback.

| Item | Value |
|---|---|
| Final rank | _pending_ |
| Percentile | _pending_ |
| Score breakdown | _pending_ |
| Judge feedback | _pending_ |

<!-- Add the results image under ../assets/ and reference it here, as in the October project. -->

When feedback arrives, this section will record what the judges asked for and what changed in response, as the October project does.

---

## 8. Packaging & Submission

The three upload artifacts (`code.zip`, `output.csv`, `chat_transcript.zip`) and their exact contents are specified in [SUBMISSION.md](SUBMISSION.md). The coding-agent trace rules are in [agent_trace_instructions.md](agent_trace_instructions.md) and the logging format in [AGENTS.md](AGENTS.md). `python code/tools/package.py` rebuilds `code.zip`, `agent-trace.zip` and `chat_transcript.zip` from a clean staging directory, extracts `code.zip` into a fresh folder, reruns the tests, the agent, the validator and the evaluator there, and requires the regenerated CSV to be byte-identical to `output.csv`.

The AI-use log for this project is [log.txt](log.txt).
