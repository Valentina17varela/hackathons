# Sample diffs

Compares the product agent's output with `dataset/sample_output.csv`. Classification: **format** (shape, key, vocabulary: always a bug) vs **judgment** (defensible reading: document, do not tune toward the sample).

**Current state:** the agent has not been built or run, so there are no real diffs yet. This file so far holds the D2 sizing study (the sample's own numbers checked against the data and the candidate rule).

## D2 study: allocation sizing (2026-12-12)

Rule under test (see `docs/decisions.md` D2): fund passing placements best-first by primary metric, each for `min(scope cap left, ad cap in effect at as_of, budget left)`.

### Mechanical check, all 37 samples

For each sample, I took the funded placements in the order `sample_output.csv` lists them and computed the amount from the data (scope cap from `case_scopes`, ad cap from `ad_limits` rows with `reported_on <= as_of` and `effective_on <= as_of`, latest first). **37 of 37 amounts match.** Reconciliation (allocations + unallocated = `budget_usd`): **37 of 37**.

This does not test the choice of placements. It tests only the amounts.

### Hand check of placement choice, 7 cases

Primary = cost per outcome (spend / latest outcome count reported by `as_of`). Secondary = numerator / denominator of the latest row reported by `as_of`.

| Case | What binds | Placements funded | Amounts | Unallocated | Rule reproduces? |
| --- | --- | --- | --- | --- | --- |
| case_02 (IKEA, limit `<= 8`) | Scope cap in two scopes; **Chicago scope_35 is `eligible = 0`** | scope_54 ad_05 ($2.74, 5%), scope_40 ad_04 ($3.95, 5%) | 77 + 77 | 17 of 171 | Yes. Cheaper Chicago deliveries in scope_35 (e.g. ad_03 at $2.10) are in an ineligible scope. In scope_54 ad_02 ($3.24) fails at 19.23%; in scope_40 ad_05 ($3.60) fails at 20%. No other eligible scope exists for the last $17. |
| case_13 (Ramp, `<= 15`) | Nothing passes | none | 0 | 200 of 200 | Yes. Eligible Northeast scope_105: every settled ad fails (25%, 28.57%, 25%); ad_56 is pending (settles 01-20, after `as_of` 01-19). Eligible West Coast scope_25: all four secondary reports pending until 01-23, after the 01-22 deadline. Cheaper scope_60 and scope_112 are ineligible. |
| case_16 (Red Bull, `<= 10`) | Ad cap + **shared scope cap** | ad_69/scope_93 ($3.62), ad_70/scope_121 ($4.56), ad_70/scope_93 ($6.64) | 30 + 89 + 45 | 36 of 200 | Yes, same order as the sample. `ad-limit_05` (reported = effective = as_of) caps ad_69 at 30; scope_93 cap 75 leaves 45 for ad_70. ad_68/scope_121 ($6.33) passes but scope_121 is already full at 89. |
| case_26 (JBL, `<= 12`) | Ad cap + scope cap + **budget** | ad_120/scope_70 ($4.50), ad_120/scope_113 ($4.82), ad_117/scope_70 ($7.11) | 25 + 87 + 50 | 0 of 162 | Yes, same order. ad_118/scope_113 ($5.09) passes but scope_113 is full at 87. Last amount is the budget remainder (162 − 25 − 87 = 50), below the 80 left under scope_70's cap of 105. |
| case_35 (Renault, `<= 18`) | Ad cap | ad_76/scope_126 ($5.00) | 50 | 20 of 70 | Yes. ad_75 is cheaper ($3.00) but `ad-limit_07` caps it at 0. ad_76 is capped at 50 by `ad-limit_08`; scope cap is 70. |
| case_636 (Copilot, `<= 6`) | Ad cap (signed rollout clearance) | ad_139/scope_327 ($4.21, 5%) | 90 | 60 of 150 | Yes. ad_142 is cheaper ($3.64) but fails at 8.33%. Cap 90 from `ad-limit_69`, scope cap 150. |
| case_637 (Copilot, `<= 6`) | Ad cap | ad_139/scope_328 ($4.21, 5%) | 120 | 30 of 150 | Yes. Same data as case_636 with cap 120 (`ad-limit_70`). |

### What the sample shows about unallocated money

- Budget not binding and money left: case_02 (17), case_16 (36), case_35 (20), case_636 (60), case_637 (30), case_01 (15). Every funded placement is at its cap.
- Nothing supportable: case_13 (200).
- Budget binding: case_26 (0 left). The last placement takes the remainder.

### Diffs and judgment calls

| # | Observation | Class | Action |
| --- | --- | --- | --- |
| 1 | No amount differences in 37 samples. | none | none |
| 2 | Filling to the cap spends up to the cap on evidence from a smaller delivery (case_01: $110 allowed, $90 observed). Consistent across all samples; `problem_statement.md` is silent on sizing. | judgment | Keep the rule. Revisit only if the judge feedback says otherwise. |
| 3 | Order of `allocations_json` entries follows the ranking (case_16, case_26). The contract does not require an order. | judgment | Emit in ranking order. Evaluator should not depend on order. |
| 4 | Test prices come from the question text, not a column (case_636/637). | note | Agent must parse `question`. |

### Exploratory funded-set check, all 37 samples (added later the same day)

A throwaway script in `/tmp` (not product code, not saved in the repo) applied D9 with a naive ranking: eligible scopes only; latest outcome and secondary rows with `reported_on <= as_of`; pending or zero-denominator rows excluded; delivery rows of the same ad and scope pooled; limit compared as an exact fraction. Ranking key: lowest cost per outcome (`cost_per_outcome`), highest net value per dollar of spend (`net_value`), most outcomes then cheaper (`max_confirmed_outcomes`).

Result: **37 of 37 samples reproduce the sample's full set of (ad, scope, amount)**. That includes case_12 and case_27 (`net_value`), case_03 (`max_confirmed_outcomes`), and case_11, 14, 25, 29 (`>=`). Caveats: the script was written after reading the samples; ties were not exercised; it ignores creatives, comparisons and tests; it does not cover the request families that have no sample (see `docs/data_guide.md` and D10, D11).

**Status of this check (D14):** the script is not evidence. It must be rebuilt as a tested module (with tie cases) before any claim of "37/37" goes into the README or the interview notes.

Sample IDs (case_01 to case_35, 636, 637) are **not** in `marketing_requests.csv` (0 of 37 overlap), so samples cannot be used as answers for scored cases.

### Not yet checked

- Real agent output vs samples (agent not built).
- Ties between passing placements.
- Request families without a worked sample: finance-terms `net_value` (10), indivisible-block `max_confirmed_outcomes` (10), contribution-in-text `net_value` (6).

## Step 2 run (2026-12-12, `code/tools/compare_samples.py`)

First real comparison of the built pipeline against `dataset/sample_output.csv`, as sets: allocations by (ad, scope, amount), unallocated, metrics by (ad, scope) with value, status, meets_limit. **30 of 37 match.** Seven diffs, all classified:

| Case | Diff | Class | Action |
| --- | --- | --- | --- |
| case_02, 07, 11, 13, 16, 22, 29, 30 | Displayed primary value at an exact half cent: we printed 7.63/3.63/9.13/4.63/8.13/3.88-3.13/7.63/3.63, the sample prints 7.62/3.62/9.12/4.62/8.12/3.12/7.62/3.62 | format | Fixed: `metrics.display` now rounds exact halves to even (ROUND_HALF_EVEN), matching every sample value; decisions still use exact fractions, so no allocation changed |
| case_03, case_12, case_27 | No metrics/allocations from us: `max_confirmed_outcomes` and `net_value` are not implemented in this step (fallback rows) | format (gap, not a judgment) | Implemented in Step 3 |
| case_33, case_35, case_636, case_637 | The only secondary rows of the funded placements use a longer window than the metric's most common `window_days` (4 against 3 for `first_order_delivery_failure_rate`/`dealer_no_show_rate`, 6 against 3 for `workflow_verification_failure_rate`). We mark them not established (`unavailable`, `meets_limit` null) and fund nothing; the sample treats the rows as confirmed and funds ad_85 $50, ad_76 $50, ad_139 $90 and $120 | judgment | Kept the D29 rule as decided ("a longer or different window than the reference is not established: meets_limit null, never funded"; reference = the window named by the metric, else its most common `window_days`). Not tuned toward the sample. Note: this contradicts the data guide's "none in the samples" claim for D29 rows — these four sample cases each have wrong-window rows in their funded placements. If the judge follows the samples instead, these four cases lose their allocations; flagging in the evaluator report is required either way |

The reference-window reading matters: under D29 as written (metric-level most common window), the four cases above never fund. A per-case reading (reference = the window the case's own eligible deliveries use) would confirm those rows and match the samples 34/37, but it is not what D29 says, and every scored case's rows are window-homogeneous, so the per-case reading would make D29 never bind at all. Kept the decided rule; the reading is the single biggest open judgment in this slice.

## Step 3 run (2026-12-12, `code/tools/compare_samples.py`)

After implementing `net_value` (ranked by net per dollar of spend, U1), `max_confirmed_outcomes` (outcomes first, then per dollar, U2) and the D16 threshold, the replay is **32 of 37**. case_03 and case_12 now match exactly (allocations, unallocated, metrics). Remaining five diffs, one cause:

| Case | Diff | Class | Action |
| --- | --- | --- | --- |
| case_27 | Our secondary status is `partial_window` for every placement (each row covers 3 days against the metric's 7-day mode), so nothing is funded and $197 is unallocated; the sample treats the same rows as confirmed/pending and funds ad_124/scope_26 $84 + ad_123/scope_07 $86. The net values themselves match (536, 620, 688...) | judgment | D29 as decided: a shorter row is `partial_window`, `meets_limit` null, never funded. Documented, not tuned |
| case_33, case_35, case_636, case_637 | Longer/different window than the metric's mode (4 or 6 against 3); we mark not established and fund nothing, the sample funds $50/$50/$90/$120 | judgment | Same D29 rule; see the Step 2 table |

All five remaining diffs are the same D29 reference-window judgment described in the Step 2 section. D16 check (FR-14): the "at least N confirmed outcomes" threshold is present in 40 scored cases and **never changes an allocation** — no otherwise-fundable placement has fewer than N pooled confirmed outcomes (verified independently of the summary line).

## Step 0 run (2026-12-13, D37: window rule follows the samples)

Re-read `dataset/output_json.md` and `problem_statement.md` for anything about secondary-metric windows: the only window text is the `partial_window` definition ("the value covers part of the measurement window") and the peer-benchmark comparability note; neither forbids funding a row whose `window_days` differs from the metric's most common window. The 5 remaining diffs (case_27, 33, 35, 636, 637 — see the Step 2/3 tables) all came from that D29 reference-window comparison, which the contract never asks for.

Data check behind the rule change (throwaway probes, not product code): no (delivery, metric) pair in `secondary_reports` has mixed `window_days` (0 of all pairs); no scored case has mixed windows for any metric inside its eligible scopes; the only metric whose name declares a window (`seven_day_uninstall_rate`) has 7-day rows only; the sample outputs use only `confirmed` and `pending` statuses. So the old comparison never chose between rows — it only disqualified fundable evidence.

Change (D37 in docs/decisions.md): `pick_secondary` takes the latest row reported by `as_of` whatever its window; `window_days` never sets a status; `partial_window` is not emitted from a window comparison. The metric-name/mode reference-window helpers (`snapshots.window_from_metric_name`, `data_access.secondary_window_mode`) were removed with their tests.

Replay after the change: **37 of 37** (`code/tools/compare_samples.py`), including case_27 (84 + 86 of 197), case_33 (50), case_35 (50), case_636 (90), case_637 (120). No remaining diffs to explain.

## Slice 4 run (2026-12-13, allocation families + D37)

After D37 (Step 0 above) and the four allocation families (D19 shared caps, D11 blocks and fixed options, D10 contributions and finance-terms reservations, D28 ranking wording — see D38 in docs/decisions.md), the sample replay stays **37 of 37** and the full 500-case run has **no fallback rows**: 418 cost_per_outcome, 30 max_confirmed_outcomes, 52 net_value. Two full runs are byte-identical (sha256 3f112f0d046028f0192ce9fa6f75bf1bf14aa2d8d5576ef8d94d5d6f1985e060) and `validate_output.py` passes.

None of the four families has a worked sample (L6): the sample requests contain no shared-cap, block, option, contribution or reservation question. Every expected amount in the family tests was hand-derived from the dataset instead (the derivations are in the test docstrings); the evaluator re-derives these cases independently.

Two non-fallback cases end with empty allocations, both hand-verified:

| Case | Reason | Hand check |
| --- | --- | --- |
| case_429 | Both ads fail the first-attempt floor (93/100 and 92/100 against >= 94%); their live-mode misroute reviews are zero, but the floor blocks both | Verified from secondary-report_2524/2525; the misroute gate itself passes (0/318, 0/435) |
| case_470 | Both finance-terms reservations have negative net (ad_101: 19 x ($5.85 - $0.60) - $135 = -$35.25; ad_102: 14 x ($7.10 - $0.60) - $135 = -$44), so the budget stays unallocated per the question | Verified from ad-limit_740/742 and the delivery outcomes |

The 8 scored cases the old D29 rule left with nothing funded (case_153, 182, 233, 275, 352, 433, 490, 592 — each has eligible-scope secondary rows whose window differs from the metric's mode) all fund under D37. case_275 hand-checked: ad_76 costs $6.32 per attended drive with 3/22 = 13.64% no-shows (limit 18), funded $130 of the $155 budget; ad_75 fails at 6/18 = 33.33%.

## Slice 5 run (2026-12-13, comparisons and creative, deterministic)

`compare_samples.py` now also compares the two columns as sets of (kind, ids, key fields): `analyzed` by comparison id + arms, `proposed` by its cost fields, creative by (ad_variant_id, source_id). Free text (findings, decision rules, proposed changes) is never compared byte-wise: the sample wording is model-written, ours is deterministic templates, so only identity and numbers are checked. Replay: **36 of 37** (was 37 of 37 on allocations/metrics only; the two columns add one diff).

Measurement first (the task's step 1): 7 of 37 samples have non-empty comparisons (case_01 and case_32 `analyzed` + `proposed`; case_30, 33, 34, 636, 637 `proposed` only) and the same 7 have a creative recommendation; the trigger wording is an explicit ask ("propose a single opening-shot test", "write a testable sentence", "specify a follow-up", "Propose an approved delivery-message test", "Recommend a single opening edit", "Draft a controlled test", "sketch the two-arm ... test"). Over the 500 scored questions: 114 cases now carry comparisons (96 `analyzed` — exactly the D30 measurement — and 130 `proposed`, overlapping), 14 with cost fields (all F11), 0 with `fits_deadline` (D22 verified), 87 with a creative recommendation (45 D18 rules, 20 video openers, 20 peer angles, 2 isolate-claim follow-ups), 2 with D21 bounds (case_642/643).

| Case | Diff | Class | Action |
| --- | --- | --- | --- |
| case_30 | Our creative target ad is ad_135 (best settled secondary among the funded ads, 5.88% in scope_71); the sample edits ad_137 (6.67% in scope_27) | judgment | Single sample discriminator for the target heuristic; kept the principled rule, documented in D39. The sample's proposed arms also name ad_137 |
| case_01 | `varied` is our derived ["presentation"] against the sample's ["video attached versus text only"]; our `held_fixed` adds "delivery dates" to the sample's six items | judgment | The recorded `ab_tests.changed_element` is prose; the short strings are a deterministic keyword mapping (D39). Numbers, arms and comparison id all match |
| case_32 | `varied` ["presentation"] vs ["flavor","composition"]; creative element "presentation" vs "cup count" | judgment | Same mapping limit; the follow-up's structure (change only the varied element) matches |
| case_33/34/636/637 | `proposed_change`/`decision_rule`/`finding` wording differs; ids, cost fields, timestamp references and rates match (case_34: video-segment_473 at 00:04–00:07.8, 29/549; case_637: $50 against $30, fits_budget false) | judgment | Model-written sample text; deterministic templates by design (NFR-03: text from a model is a later, optional layer) |
| case_30 (creative source) | Our copy recommendation carries source_id ad_135 where the sample omits source_id entirely; case_636/637's sample entries do carry source_id ad_139 and ours matches there | judgment | The samples are inconsistent on the optional field; we always cite the copy's ad id |

Not derivable without a model (recorded for the README): what the frame actually shows (the sample's "phone shot", "pickup-time selector" wording; our video opener cites the segment metrics and timestamp but cannot name the content), whether an artwork satisfies a D18 requirement (restated with its limit-row id, marked unverified, no funding gate in this slice), and the free-text wording itself. Also flagged, not a derivation gap: case_642's worst-case gate (worst 2/100 = 2% passes inclusively, but the pending arm stays unfunded under D24 — an `allocate.py` rule out of scope this slice; see D39).

Two full runs byte-identical (sha256 f0378b3bd72d96398694a1fca976551beda037bc1cef226149e5e19e8e028b8e), `validate_output.py` passes, `git status dataset/` clean.
