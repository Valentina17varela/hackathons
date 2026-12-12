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
