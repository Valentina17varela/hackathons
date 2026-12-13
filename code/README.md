# Solution README — Are the Campaigns Working? (December 2026)

Deterministic campaign-allocation agent for the 500 scored requests in
`dataset/marketing_requests.csv`. Standard-library Python, no model calls.

## Requirements

- Python >= 3.9 (developed and tested on 3.9.6)
- `pytest` for the tests (the only dependency, `requirements.txt`)
- `ffmpeg` optional: without it, creative claims needing artwork inspection are marked `unverified` instead of gating funding (D3/D18)

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run

Extract `code.zip` into a `code/` subfolder with the kickoff `dataset/`
folder beside it (the tests expect this layout), then from that parent
folder run:

```bash
# 1. Generate output.csv (one command, reproduces the submitted file)
python code/main.py --requests dataset/marketing_requests.csv --out output.csv --dataset dataset
# 2. Validate the CSV against the output contract (C01-C20)
python code/validate_output.py --output output.csv --requests dataset/marketing_requests.csv --dataset dataset --check-order
# 3. Run the independent evaluator (writes evaluation_rerun.md)
python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv --out evaluation_rerun.md --dataset dataset
# 4. Write the per-case agent traces (500 files under code/traces/)
python code/tools/make_traces.py --requests dataset/marketing_requests.csv --dataset dataset
# 5. Test suite (needs step 1's output.csv in this folder)
python -m pytest code/tests -q
```

Inside the repository checkout the same commands work unchanged.
`tools/package.py` (run from the checkout) rebuilds `code.zip`,
`agent-trace.zip` and `chat_transcript.zip` from a clean
`submission-stage/` directory, then verifies `code.zip` by extracting it
into a fresh temp directory with a copy of the dataset and rerunning
steps 1-5 there; the regenerated CSV must be byte-identical.

## Architecture

One pass per request: parse the question text for allocation inputs
(blocks, fixed options, finance terms, shared caps, contributions,
ranking wording), build one placement per (ad, eligible scope) from the
deliveries visible at the cutoff, pool deliveries of one arm, compute
the primary and secondary metrics with exact `Fraction`/`Decimal`
arithmetic, drop placements that fail the secondary limit or have
pending/zero evidence, rank the survivors by the objective, and size
each funded placement to `min(scope cap left, ad cap, budget left)`.
Comparisons and creative recommendations come from the same placement
state; `contract.py` assembles the CSV row.

| Module | Job |
| --- | --- |
| `main.py` | CLI entry; per-case pipeline; D36 fallback rows |
| `agent/data_access.py` | **the only `agent/` module that opens the SQLite files**; read-only; applies `as_of` to every query |
| `agent/snapshots.py` | usable outcome/secondary snapshot; status mapping (D15, D37) |
| `agent/metrics.py` | exact arithmetic: rates, cost per outcome, net value, floor projections, inclusive limit checks (D14) |
| `agent/placements.py` | eligible (ad, scope) candidates; arm pooling (U10); ad/scope caps (D1, D4, D12) |
| `agent/question_parse.py` | two-path extraction of every prose number; mode detection (D10, D11, D19, D28) |
| `agent/allocate.py` | ranking, sizing, blocks, options, reservations, thresholds (D9, D11, D16, D23, D24) |
| `agent/comparisons.py` | `analyzed`/`proposed` A/B comparisons; pending arms; test cost (D17, D22, D25, D30) |
| `agent/creative.py` | creative recommendations from catalog copy, video segment metrics, peer angles (D3, D6, D18) |
| `agent/contract.py` | row assembly, ordering (U12), compact JSON, CSV writing |
| `agent/fallbacks.py` | unsupported-family detection and the D36 fallback row |
| `validate_output.py` | contract validator, checks C01-C20 |
| `evaluation/main.py`, `evaluation/independent.py` | evaluator: re-derives every case from the dataset without importing the decision modules |
| `tools/make_traces.py`, `tools/package.py` | per-case traces; submission packaging + verification |
| `tests/` | one test file per module, table-driven from cited cases |

## The `as_of` cutoff

Every historical record (delivery, outcome/secondary report, ad limit,
comparison) counts only if dated at or before the request's `as_of`; a
limit must also be effective by then (D1). The cutoff is applied in
exactly one place, `agent/data_access.py`, so no decision module can
see post-cutoff evidence, and the evaluator — which keeps its own
SQLite access by design — re-derives the same cutoff view independently.

## Model usage and cost

**The submitted run made zero model calls.** All numbers come from
exact arithmetic and all judgment calls from deterministic rules and
regexes; the two-path prose extraction is two independent regex paths,
not a parser-plus-model pair. `evaluation/usage_report.md` reports zero
calls, tokens and cost. No API key, no network access, and no model
nondeterminism: the same inputs always give the same CSV.

## Comparisons and evaluator

An `analyzed` comparison is emitted whenever a recorded A/B test has a
delivery in an eligible scope reported by `as_of` (D25/D30), with both
arms' pooled numbers; a pending arm is reported, never funded (D17). A
`proposed` test only when the question asks, with cost fields only when
it states prices (D22: no question states a result date, so
`fits_deadline` is never emitted). The evaluator re-derives every case
from the dataset with its own queries and checks the agent's row on
three axes — evidence, reasoning, decision; `evaluation/evaluation.md`
has one verdict per case.

## Determinism

No wall-clock reads, no randomness, every set/dict iterated in sorted
order. Two full runs give a byte-identical `output.csv`:

```bash
python code/main.py --requests dataset/marketing_requests.csv --out a.csv --dataset dataset
python code/main.py --requests dataset/marketing_requests.csv --out b.csv --dataset dataset
shasum -a 256 a.csv b.csv   # Linux: sha256sum
```
`tools/package.py` does this automatically (fresh run vs. the submitted
`output.csv`, SHA-256) and writes the ZIPs with fixed timestamps so
their hashes are stable across rebuilds.

## Traces

`traces/<case_id>.json` (500 files, written by `tools/make_traces.py`)
records per case: family label, objective, evidence IDs, ranking order,
funded placements, rejection reasons, and the emitted comparison and
creative counts. Fields the pipeline does not expose are omitted with a
note, never invented: full ranking order is unavailable for the block,
options and reservation modes (they rank candidates internally and
expose only the booked result), and per-placement reasons for fallback rows.

## Known limitations (L1-L12, docs/decisions.md)

- **L1** fill-to-cap sizes from a smaller historical delivery; only confirmed passing placements get money and the rationale states observed spend.
- **L2** `remaining_capacity` unit unknown; `max_spend_usd` is used as the cap.
- **L3** limits effective after `as_of` are ignored; the rationale notes the pending capacity.
- **L4** prose-extracted inputs: one wrong amount flips a decision; two-path extraction plus evaluator fixture checks mitigate.
- **L5** creative claims needing artwork inspection are `unverified` (no vision model); segment metrics and copy lines are cited where they decide.
- **L6** no worked sample for reservations, blocks, contributions and most comparisons; the evaluator re-derives these independently.
- **L7** NULL scope cap, minimum-evidence and creative-rule readings are assumptions; flagged in rationales, listed by the evaluator.
- **L8** snapshot rules have no multi-snapshot sample; question text wins, the evaluator re-derives the usable snapshot.
- **L9** the evaluation cannot prove an image/video was really inspected; claims stay narrow and cite exact timestamps or copy lines.
- **L10** no model was chosen or billed; the provisional model decision (D34) was never exercised.
- **L11** no recorded model responses ship, so offline and live runs cannot diverge today; a future model integration would document both.
- **L12** `window_days` never changes a secondary row's status (D37); if the scorer intended a reference-window rule, affected rows follow the samples.

## Decisions worth knowing

- **D24** — a pending secondary, or a pending/zero primary count, is never funded, however attractive the other numbers look.
- **D37** — the latest secondary row reported by `as_of` is used whatever its window; the contract is silent and the samples fund such rows, so the samples win.
- **D39** — comparisons and creative are deterministic (no model, no vision) in this run; the creative-rule gate (D18) restates the requirement and marks the artwork read `unverified`.
