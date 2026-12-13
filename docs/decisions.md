# Decisions

Updated 2026-12-13. Every rule below was decided by the person (D15-D22 and D23-D32 are recommendations that the person accepted), except D37, which follows the step-0 instruction: where the contract text does not forbid what the samples do, the samples win. "Open assumption" means the data does not settle it. O2 (scoring-time model) is provisional (D34). O3 (deadline and interview time) is stated by the person and **unverified** (D35): do not repeat it as verified in any file; no URL has been given.

## Rules

| ID | Topic | Rule | Status |
| --- | --- | --- | --- |
| D1 | `ad_limits` cutoff | A limit row counts only if `reported_on <= as_of` AND `effective_on <= as_of`. For several rows on one (scope, ad), use the latest in effect; never sum. A later-effective row may be mentioned in the rationale, never allocated | Decided |
| D2, D9 | Allocation sizing | Rank eligible placements that pass the secondary limit by the primary metric (best first). Fund each for `min(scope cap left, ad cap in effect at as_of, budget left)`. The scope cap is shared by all ads in the scope. Whatever is left is `unallocated_budget_usd` | Decided. Judgment call (the statement is silent); reproduces the amounts of 37/37 samples |
| D3 | Video | ffmpeg extracts frames at deterministic timestamps (chosen from `video_segment_metrics` when available); a vision step reads them; cache by (file, timestamp); temperature 0; cite timestamps from the start of the original video. If ffmpeg is missing, mark the creative claim unverified. Images go straight to vision | Decided. ffmpeg verified on `case_01` |
| D4 | `remaining_capacity` | Unit not defined; read as fulfillment units, not dollars. Value 0 blocks spend. For positive values the dollar cap is `max_spend_usd` | Open assumption (only one positive row) |
| D5 | Contract extras | Extra keys the samples use are allowed: `spend_usd` and `qualifying_outcomes` in `decision_metrics_json`; `reason` and `source_id` in `creative_recommendations_json`. The validator accepts them and still enforces required keys | Decided |
| D6 | Peer ads | Link by `ads.campaign_id = request.campaign_id` with `ad_source = 'peer'`. Peer scopes (`case_id` and `eligible` NULL) are benchmark-only, never funded. Use a peer number only if goal, audience and measurement window are all comparable; otherwise the peer gives an idea only. Use the case's own window first (collect it per case in Phase 2) | Decided |
| D7 | Budget | The rollout budget is the request's `budget_usd`; the brief's budget is context. Every row must satisfy `sum(allocations) + unallocated == budget_usd`. `available_for_test_usd = budget_usd - rollout` | Decided (37/37 samples reconcile) |
| D10 | Inputs in question text | Test prices, thresholds, per-ad contributions and projection procedures live in the question. Extract them with two independent paths (deterministic parsing and a model cross-check); flag any disagreement; the evaluator re-extracts independently. A contribution term not effective at `as_of` means that ad has no usable economics and is not funded | Decided |
| D11 | Reservations and blocks | For "book at most one complete block at its signed amount, no partial blocks" and "full-budget alternatives" requests (10 + 10 scored): book one block at its signed price or nothing; D9 does not apply. The block price must be at most the remaining budget and at most the scope cap (when a cap exists). Detect the mode from the question text, not from `objective` alone | Decided |
| D12 | NULL scope cap | An eligible scope with `max_spend_usd` NULL means no scope-level cap declared; only the remaining budget and any ad cap bound it. The rationale of affected rows says no scope cap was available. The evaluator lists every case that relied on this | Open assumption (80 scopes, 73 cases, none in the samples) |
| D13 | Derived numbers | A number the question asks for that has no output field goes in the rationale. Add an extra field only when the request explicitly asks for it (names: D21) | Decided |
| D14 | Arithmetic | `Fraction` or `Decimal` for projections, rates and limit checks. Limits are inclusive (`<=`, `>=`). Projected counts round down (`case_59`: floor(28.998) = 28). The exploratory script used for the D2 check is not evidence; rebuild it as a tested module with tie cases before claiming "37/37" anywhere | Decided |
| D15 | Qualifying snapshot | A snapshot counts as the qualifying count only if it is outcome-stage, `count` is not NULL, and its definition is empty or names a signed, final, reconciled or qualifying count. Dashboard, operational, provisional, placeholder and planning rows never count (they may be cited to explain demand). If the question says which snapshot replaces which, the question wins. Example: `case_164`, blind "latest" gives 27, the usable value is 23 | Decided |
| D16 | "Unproven option" | For "require at least N confirmed outcomes before funding": count confirmed outcomes per placement (ad x scope, deliveries pooled); pending does not count. Below N: no rollout money, may be proposed as a test. At or above N: normal rules. Check on the 40 requests whether the threshold ever binds; if never, say so | Open assumption (40 requests) |
| D17 | Pending arm in an A/B | Report an `analyzed` comparison with both arms; the pending arm's secondary is `pending`, `meets_limit` null; do not fund the edited arm on an unsettled result; state what settled result would change the plan (`case_85`) | Decided |
| D18 | Creative rules in `ad_limits.reason` | Treat the text as a hard requirement. Fund an ad only if inspection confirms it, with a cited timestamp, image detail or line of copy. If it cannot be verified, do not fund it | Open assumption (about 20 requests) |
| D19 | Shared caps | Extract the cap in effect at `as_of` (latest effective date not after `as_of`) and apply it as a combined limit over the ads it names. Use the two-path extraction (D10). `case_82`: the $110 cap (effective 10-05) replaces the $133 cap (effective 09-29) at `as_of` 10-06 | Decided |
| D20 | "Which breakdown matters" | Compute the primary metric by each delivery dimension (region, platform, age band, device) over the eligible deliveries and name the dimension whose split best separates the results. Claim a cause only when a comparison isolates it; otherwise say the evidence does not isolate it | Decided |
| D21 | Bounds fields | Add extra fields in the matching `decision_metrics_json` entry: `best_case_value`, `worst_case_value`, `max_additional_tolerable`, and repeat the numbers in the rationale (`case_642`) | Decided |
| D22 | `fits_deadline` | Omit it unless the question states a date for using the test result. None of the 14 priced-test requests does, and samples `case_636` and `case_637` omit it. Still implement the check generically | Decided |
| D23 | Tie-break (was Q1) | When passing placements tie on the ranking key (exact fractions): more confirmed outcomes first, then natural ad ID (`ad_2`, `ad_12`, `ad_100`), then scope number. Applies to every ranking, block ranking included (reading of a general rule). 25 of 418 scored `cost_per_outcome` cases have an exact tie | Decided. Tests required |
| D24 | Evidence that cannot establish a pass (was Q2) | Never fund a placement with a pending secondary, or a pending or zero primary count (cost per outcome undefined). 31 scored cases have a passing placement with a pending primary count (32 placements); 10 have one with zero outcomes. `partial_window` and `unavailable` secondaries have `meets_limit` null, so they do not pass under D9. Longer- or different-window rows: D29 | Decided |
| D25 | When to emit arrays (was Q3) | Emit proposed tests and creative recommendations only when the question asks. Emit an `analyzed` comparison whenever the case has a recorded comparison that affects the decision, even if the question does not mention it. Operational meaning: D30. Measured: all 96 scored and both sample comparisons meet it, so the qualifier excludes none | Decided |
| D26 | Cost and runtime (was Q4) | Measure cost per request first, on the 37 samples (tokens and cost per request). The person then sets the caps. No cap now. Cost, tokens and runtime are measured in the same run (D31) | Decided |
| D27 | Recorded model responses (was Q5) | Ship the recorded model responses in `code.zip` as ONE clearly named trace file, not a cache folder. The solution README explains it and how to rerun live with an API key. Check its size when packaging. This is the one exception to the guide's "exclude caches". The file name is chosen at build time | Decided |
| D28 | Question wording vs default ranking (was Q6) | The question wording overrides the default ranking only if the deterministic parser and the model cross-check agree. If they disagree, use the default and flag it in the rationale and in the evaluator report | Decided |
| D29 | Not-comparable windows (was R1) | A secondary row with a longer or different window than the reference is "not established": `meets_limit` null, never funded, same as `partial_window`. Data: 28 rows, 27 in eligible scopes, 5 metrics; none in the samples | Superseded by D37 (2026-12-13) |
| D30 | Comparisons that affect the decision (was R2) | A recorded comparison affects the decision if it has a delivery in an eligible scope of the case with `reported_on <= as_of`. All 96 scored and both sample comparisons qualify | Decided |
| D31 | Cost, tokens, runtime (was R3) | Measure cost and tokens in the same 37-sample run (wall time is recorded too, NFR-05). The person sets the caps afterwards | Decided |
| D32 | Traces vs recorded responses (was R4) | Keep the scored per-case traces and the D27 recorded-responses file as two separate files | Decided |
| D33 | Python and environment | Use the installed Python 3.9.6 in a virtual environment (`.venv`, already git-ignored). Write 3.9-compatible code (no `match`, no `X \| Y` types). Standard library only, plus `pytest` for tests. The solution README declares Python >= 3.9. This implies the model client uses `urllib`, not an SDK | Decided |
| D34 | Scoring model (O2) | One model for everything (vision, extraction, text). The person's recommendation: `claude-sonnet-5-5`, temperature 0, API key only from the environment variable `ANTHROPIC_API_KEY`, behind a plain model-client interface. The person confirms the final choice after the 37-sample cost run (D31). Until then the README names the model as provisional | Provisional |
| D35 | Event timing (O3), **stated by the person, not verified** | 24-hour event. Challenge ends 13 Dec 2026 18:00 IST. A mandatory 30-minute voice AI interview is due 13 Dec 19:00 IST. No URL given. Not to be stated as verified anywhere. Arithmetic only, using the real clock when recorded (2026-12-12 12:58 -05:00 = 23:28 IST): about 18 h 31 min to the stated end and 19 h 31 min to the stated interview time | Unverified |
| D36 | Time priority and fallback | A complete, valid `output.csv` comes before edge cases. If time runs short, cut vision depth first, then the unsampled families. A cut family returns, for each of its cases: nothing funded, the full budget in `unallocated_budget_usd`, empty JSON arrays in all five `_json` columns, and a rationale saying the family was not analyzed. The evaluator verdict for such a case says "not analyzed". The person decides which families are cut, at the time; ask before any cut | Decided |
| D37 | Secondary windows (supersedes D29) | `window_days` never changes a secondary row's status: the latest row reported by `as_of` is used whatever its window, and `partial_window` is not emitted from a window comparison. What the text says: `dataset/output_json.md` only defines `partial_window` as "the value covers part of the measurement window" and `problem_statement.md` says nothing about reference windows, so nothing forbids funding a row whose window differs from the metric's most common window. What the samples show: 5 of 37 samples (case_27, 33, 35, 636, 637) fund placements whose only secondary rows use a shorter or longer window than the metric's mode, with status `confirmed`. Why: the contract is silent, the samples are the authority the scorer grades against, and in this dataset every (delivery, metric) pair and every case's rows of a metric are window-homogeneous, so the old reference-window comparison never chose between rows — it only disqualified fundable evidence. Replay after the change: 37/37 (docs/sample_diffs.md) | Decided (step 0, follows the samples) |
| D38 | Slice-4 family implementations (D10, D11, D19, D28), measured on the scored questions | Implemented in `agent/question_parse.py` + `agent/allocate.py`. D19: the shared cap in effect at `as_of` is one more cap, shared by the named ads across scopes, filled in rank order (18 cases; two-path extraction, disagreement falls back). D11: two shapes — the generic signed-block wording (10 cases, price cross-checked between the limit row's `max_spend_usd` and the "$N total" of its reason, projection `floor(price x outcomes / spend)`, secondary on settled history, at most one block, ranked by projected count with D23 ties) and the Starbucks fixed-options wording (case_293/442, three options parsed from the text with two paths, combined projected secondary rate, per-market cap when stated, best feasible option booked). D10: two shapes — contributions stated in the question (6 cases, normal U1 ranking with the per-ad value) and full-budget finance-terms reservations (10 cases, contribution from the limit row's reason, price cross-checked against `max_spend_usd`, `net = floor-projected outcomes x (contribution - incentive) - price`, booked only at positive net). D28: all three scored ranking wordings state the default cost-per ranking, so no override ever applies; a ranking verb in a third-person form ("the report ranks ads by installs", case_22) is descriptive and ignored, and case_429's "require zero live-mode misroutes" is a separate eligibility gate on the pooled `live_mode_misrouting_rate`. A prose number whose two extraction paths disagree keeps the D36 fallback for that case; a ranking-path disagreement uses the default and flags the row (D28). No worked sample exists for any of these families (L6): every expected amount in the tests was hand-derived from the data and the evaluator re-derives them independently | Decided (implemented 2026-12-13; tests: `code/tests/test_shared_cap.py`, `test_blocks.py`, `test_contributions.py`, `test_ranking.py`) |

## Rules from the walkthroughs

| Rule | Decision |
| --- | --- |
| U1 | `net_value` ranks by net value per dollar of spend. Always check the question wording |
| U2 | `max_confirmed_outcomes`: outcomes first, then per dollar |
| U4 | `meets_limit` is decided with the exact fraction; the 2-decimal value is display only. `case_03`: 1/23 = 4.35% passes, 2/23 = 8.70% fails, so the tolerable count is 1 |
| U10 | Pool deliveries of one arm only when the evidence supports it (the 10 pairs found are same ad, scope and date, split about 60/40, both in one arm) |
| U11 | Status `projected` for floor-projected values; secondary values from settled history stay `confirmed` |
| U12 | `allocations_json` in funding/rank order; `decision_metrics_json` sorted by `ad_id` in natural numeric order (`ad_2`, `ad_12`, `ad_100`), ties by scope number. The evaluator must not depend on order |

## Status mapping (outcome and secondary reports)

| Row | Status |
| --- | --- |
| `count` not NULL and `settles_on` NULL | `confirmed` |
| `count` NULL and `settles_on` set | `pending` (schema constraint) |
| Only the cumulative snapshot visible at `as_of` | `confirmed` (later rows are invisible), unless its definition fails D15 |
| "Dashboard placeholder..." | Not a qualifying count; the delivery still has its real outcome row (`case_109`: the settled zero is `confirmed`, value 0; a placeholder zero is not) |
| "Session denominator ... final day is incomplete" | `partial_window`; found only in ineligible reference scopes |
| Secondary window | `window_days` never changes the status (D37): the latest row reported by `as_of` is used whatever its window. `partial_window` is kept in the contract vocabulary but no signal in this dataset produces it (no definition column; every (delivery, metric) pair is window-homogeneous) |

## Known limitations (copy into the solution README in Phase 5)

| ID | Limitation | Mitigation |
| --- | --- | --- |
| L1 | Fill-to-cap (D9) spends up to the cap on evidence from a smaller delivery (`case_01`: $110 allowed, $90 observed) | Only placements with a confirmed primary and a passing, confirmed secondary get money; the rationale states the observed spend |
| L2 | `remaining_capacity` unit unknown (D4) | Use `max_spend_usd` as the dollar cap |
| L3 | Rows with `effective_on > as_of` are ignored (D1); under-funding if capacity arrives before the deadline | The rationale mentions the pending capacity |
| L4 | Inputs read from prose (D10): one wrong amount flips a decision (`case_36` vs `case_532`, $22 vs $18) | Two-path extraction; the evaluator checks fixtures |
| L5 | Creative claims depend on frames and a vision model (D3); ffmpeg may be missing on the grader | Temperature 0, cache, README lists ffmpeg, fall back to segment metrics and mark the claim unverified |
| L6 | No worked sample for finance-terms `net_value` (10), blocks (10), contribution-in-text (6), the 96 A/B comparisons and the language comparisons | The evaluator re-derives these cases independently |
| L7 | NULL scope cap (D12), "unproven option" (D16) and creative-rule (D18) readings are assumptions | Rationale flags; the evaluator lists the cases that relied on them |
| L8 | Snapshot and window rules (D15, status map) have no multi-snapshot sample (167 pairs in scored cases) | Question text wins; the evaluator re-derives the usable snapshot |
| L9 | The evaluation does not measure whether the model really looked at an image or video | Cite an exact timestamp or copy line; keep claims narrow |
| L10 | Scoring model provisional (D34); deadline and interview time stated by the person, unverified (D35) | The person confirms the model after the cost run and verifies the times on the official page |
| L11 | Recorded model responses ship as one file (D27); a live rerun with an API key can differ because model output is not guaranteed identical | Temperature 0; the shipped file reproduces the submitted `output.csv` offline; the README explains both modes |
| L12 | Superseded by D37: `window_days` no longer affects funding; if the scorer intended a reference-window rule, the 28 once-disqualified rows (27 in eligible scopes, 5 metrics) are now funded like the samples | None under the D37 rule; the evaluator lists any case the scorer marks wrong on a window | Replay 37/37 (docs/sample_diffs.md) |
| L13 | Applies only if a family is cut for time (D36): its cases return nothing funded, empty arrays and a "not analyzed" rationale | Cases in that family score no allocation | The README and the evaluator report list the cut families and the number of cases |

## Interview notes (concrete cases)

- **Sizing (D9).** Statement silent; all 37 samples fill winners to the cap. `case_01`: Seattle video $110 (scope cap), Boston text $55 (ad cap below the $70 scope cap), $15 unallocated. `case_16`: the scope cap is shared (30 + 45 = 75). `case_26`: the budget binds (last placement gets the $50 remainder). Weak point: L1.
- **Cutoff.** `case_01`: `secondary-report_05` (0 of 28, reported 06-08) is after `as_of` 06-05 and would make Seattle text look perfect. Same in `case_12` and `case_03`.
- **Primary vs secondary.** `case_01`: Boston video is cheapest ($6) but 12% uninstalls fails the 10% limit; Boston text ($9, 4%) is funded. `case_03`: ad_08 has the most outcomes (19) but fails at 4/23 = 17.39% against 6%; ad_06 passes at 4.17%.
- **Unallocated.** `case_13`: nothing of $200 is funded (Northeast fails or is pending; West Coast reports arrive after the deadline).
- **Question-text inputs.** `case_36` and `case_532` differ only in one contribution amount; extraction decides the answer.

## Requirements and acceptance checks

Phase 2, 2026-12-12. **Proposed: nothing here is built.** The rules come from D1-D36 above (D23-D36 were decided on 2026-12-12). No requirement carries an `OPEN` or `BLOCKED` marker any more (R1-R4 became D29-D32); no answer is assumed. `Sample` = a worked sample exists (case IDs) or `No` = no worked sample, so the evaluator must re-derive the answer independently. O2 is provisional (D34) and O3 is unverified (D35): requirements name the model only through the interface and never state a date as verified.

### 1. Module map (all under `code/`)

| Module | Job |
| --- | --- |
| `main.py` | CLI entry: `python code/main.py --requests dataset/marketing_requests.csv --out output.csv [--cases ID,...] [--offline]`. Runs the pipeline per request, writes the CSV |
| `agent/config.py` | Paths and environment variable names; no values. Model name and API key come from the environment |
| `agent/data_access.py` | **The only module of `agent/` that opens the SQLite files** (the independent evaluator has its own access by design). Read-only; applies `as_of` to every query (D1, D14 statuses) |
| `agent/snapshots.py` | Pick the usable outcome and secondary row; map to status (D15, status mapping, secondary window rule) |
| `agent/metrics.py` | Exact arithmetic (`Fraction`): cost per outcome, net value, rates, inclusive limit checks, floor projections, bounds (D14) |
| `agent/placements.py` | Build (ad, scope) candidates from deliveries; pool arms (U10); eligibility; ad caps, scope caps, NULL cap, shared caps (D1, D4, D12, D19) |
| `agent/allocate.py` | Rank and size (D9, U1, U2); blocks and reservations (D11); minimum evidence (D16); budget arithmetic (D7) |
| `agent/question_parse.py` | Two-path extraction from question text: deterministic parser plus a model cross-check; disagreement flag; mode detection (D10, D11, D19) |
| `agent/creative.py` | ffmpeg frames at deterministic timestamps, vision step, frame-description cache, citations, ad-limit creative rules (D3, D18) |
| `agent/comparisons.py` | `analyzed` and `proposed` comparisons; pooled arms; pending arm; language check; test cost and fit (D17, D22, U10) |
| `agent/peers.py` | Peer and reference-extract comparability; idea-only fallback (D6) |
| `agent/breakdown.py` | Which delivery dimension matters (D20) |
| `agent/rationale.py` | Rationale text and derived numbers; every number checked against computed values (D13, D21) |
| `agent/contract.py` | Assemble one row, sort (U12), compact JSON, write CSV (UTF-8, LF) |
| `agent/llm.py` | Plain model-client interface (one model, D34), standard-library `urllib` only (D33), model identifier in one config value: temperature 0, key from the environment, call cache keyed by request hash, token ledger |
| `agent/usage.py` | Aggregate the ledger into `evaluation/usage_report.md` |
| `agent/trace.py` | Per-case trace file (records retrieved, decisions, model calls); no secrets |
| `validate_output.py` | Contract validator (section 5) |
| `evaluation/main.py` | Evaluator entry; writes `evaluation/evaluation.md` (one verdict per case) |
| `evaluation/independent.py` | Re-derives every case from the SQLite files with its own queries, without importing `agent/` |
| `evaluation/checks_evidence.py`, `checks_reasoning.py`, `checks_decision.py` | The three axes |
| `tests/` | One test file per module; table-driven tests from the cases cited below |
| `requirements.txt`, `.env.example` | Dependencies; variable names only |

### 2. Functional requirements

| ID | Requirement | Module | Acceptance check | Sample | Rule |
| --- | --- | --- | --- | --- | --- |
| FR-01 | Read the request file; reject a malformed row loudly | `main.py` | `pytest tests/test_main.py`: 500 rows parsed, 500 unique `case_id`; a row with a missing column fails the run | n/a | |
| FR-02 | Cutoff in retrieval: no row with `reported_on > as_of`, `effective_on > as_of` or `delivery_date > as_of` ever leaves `data_access`; money columns come back as exact `Decimal` built from the stored value (D14) | `data_access` | Synthetic DB with rows at `as_of` and `as_of + 1 day`: only the first returned. Full run: zero post-cutoff records in any trace (54 outcome, 11 secondary rows exist after `as_of`) | Yes: case_01 (`secondary-report_05`), case_12, case_03 | D1 |
| FR-03 | Only eligible scopes of the case are fundable; peer scopes (`case_id` NULL) and `eligible = 0` never | `placements` | Test with case_02 (`scope_35` ineligible, cheaper); validator C08 on the full run | Yes: case_02, case_03 | D6 |
| FR-04 | Choose the usable outcome snapshot and status: pending, confirmed, placeholder and dashboard rules; the question text wins on replacement | `snapshots` | Table test: case_164 -> 23; case_323 -> 13; case_59 -> 220 `confirmed`; case_83 (only open row) -> `pending`; case_109 -> 0 `confirmed`; case_161 -> 83; case_71 -> 51 | **No** | D15 |
| FR-05 | Secondary window rule (D37, supersedes the D29 reading): `window_days` never changes the status; the latest row reported by `as_of` is used whatever its window; `partial_window` is not emitted from a window comparison | `snapshots` | Table test on the 49 mixed-window rows (7 metrics): every settled row is `confirmed` | Yes: case_27, 33, 35, 636, 637 | D37 |
| FR-06 | Exact metrics and inclusive limit checks; display rounded to 2 decimals and never used for the decision | `metrics` | Tests: 1/23 vs 6% passes, 2/23 fails; 95/100 vs `>= 95` passes (case_382); 104/130 vs `>= 80` passes (case_349); floor(28.998) = 28 (case_59). Grep: no `float(` in `metrics.py` | Yes: case_01 values, case_03 | D14, U4 |
| FR-07 | Build one placement per (ad, scope); pool several deliveries of one arm only when same ad, scope and arm (10 pairs) and list the delivery IDs | `placements` | Test with case_412: spend and outcomes summed, both delivery IDs in the evidence | **No** | U10 |
| FR-08 | Ad cap in effect at `as_of`: latest row with `reported_on` and `effective_on` both <= `as_of`; never sum; `remaining_capacity = 0` blocks | `placements` | Tests: row at `as_of + 1 day` ignored, at `as_of` applied; two rows on one pair use the later | Yes: case_01 (`ad-limit_01`), case_16, case_26, case_35 | D1, D4 |
| FR-09 | Scope cap shared by all ads in the scope; NULL cap on an eligible scope = no scope cap, and the rationale says so | `placements`, `rationale` | Test case_16: 30 + 45 = 75; NULL-cap test (case_63): amount = min(budget left, ad cap), note present | Cap: Yes (case_16, case_26). NULL cap: **No** | D9, D12 |
| FR-10 | Rank and size: lowest cost per outcome; `net_value` by net per dollar of spend (check the question wording); `max_confirmed_outcomes` by outcomes then per dollar; size `min(scope cap left, ad cap, budget left)` | `allocate` | **Sample replay:** run the 37 sample requests; every (ad, scope, amount) equals `sample_output.csv`, or the difference is classified in `docs/sample_diffs.md`. **Tie tests (D23):** equal ratio -> more confirmed outcomes first, then natural ad ID (`ad_2` before `ad_12`), then scope number, with exact fractions. **Wording test (D28):** an overriding ranking instruction is applied only when parser and model agree; otherwise the default order is used and the case is flagged | Yes: 37 samples | D9, U1, U2, D23 (ties), D28 (wording) |
| FR-11 | Fund only a placement whose secondary check is `meets_limit = true` on confirmed evidence; a pending secondary is never funded (partial, unavailable and different-window rows have `meets_limit` null) | `allocate` | Tests: case_01 Seattle text (pending) gets 0; case_13 funds nothing | Pending: Yes (case_01, case_13). Partial, unavailable: **No** | D24, D29 |
| FR-12 | Primary metric gating: zero outcomes (cost undefined) and pending primary count | `metrics`, `allocate` | Test: 10 scored cases have a passing placement with zero outcomes; 31 have one with a pending count | **No** | D24: a pending or zero primary count is never funded |
| FR-13 | Budget arithmetic: allocations + unallocated == `budget_usd`; unallocated uses rollout only | `allocate`, `contract` | Validator C10 on every row; property test over random placements | Yes: 37/37 reconcile | D7 |
| FR-14 | Minimum evidence from the text ("at least N confirmed outcomes"): pooled confirmed outcomes per placement; pending does not count; below N no rollout (may be proposed as a test); report whether the threshold ever binds across the 40 requests | `question_parse`, `allocate` | Tests with case_43 (N = 9); the evaluator prints how many of the 40 cases the threshold changed | **No** | D16 |
| FR-15 | Mode detection from the text: indivisible block, full-budget reservation, or normal. Block: price <= budget and <= scope cap (if one exists); at most one; floor projection; rank per the question; secondary on settled history | `question_parse`, `allocate` | Tests: case_54 (blocks $150 and $71, budget $160), case_63 (NULL cap), a block above the budget rejected | **No** (10 + 10 scored) | D11 |
| FR-16 | Economics from the text or `ad_limits.reason`: contribution per order, incentive, effective date; a term not effective at `as_of` means no usable economics, not funded | `question_parse`, `placements` | case_59: ad_101 net 46.65, ad_102 net 26.00, book ad_101 for 135; contribution-in-text pairs (measured net per dollar): case_36 ad_09 3.595 vs ad_11 3.177 -> ad_09 leads; case_532 (ad_09 at $18) 2.424 vs 2.805 -> ad_11 leads; case_44/569 and case_158/296 flip the same way | **No** (16) | D10, D11 |
| FR-17 | Shared cap over several ads, dated in the question: use the cap in effect at `as_of`, combined across the named ads | `question_parse`, `allocate` | case_82: $110 (effective 10-05) replaces $133 (effective 09-29) at `as_of` 10-06; sum over both ads <= 110 | **No** (18) | D19 |
| FR-18 | Two-path extraction of every number read from prose (prices, fees, thresholds, caps, contributions, incentives, procedure steps); disagreement flagged in the trace and the rationale | `question_parse` | Fixture file of question texts with expected fields; both paths must match the fixture; a forced disagreement is flagged | Prices: Yes (case_636, 637). Others: **No** | D10, D28 (wording override needs parser and model agreement; a disagreement is flagged) |
| FR-19 | `decision_metrics_json`: one entry per eligible (ad, scope) with data; primary and secondary with name, value, unit, status; secondary with operator, limit, `meets_limit`; `projected` for floor-projected values; optional extras; bounds fields when asked | `contract` | Validator C11-C13 on the full run; sample replay compares values | Yes: all samples. Bounds, projected: **No** | D5, D21, U11 |
| FR-20 | Derived numbers asked for go in the rationale (tolerable late orders, percentage-point gap); extra field only when explicitly asked; every number in the rationale is in the computed set | `rationale` | Test: case_03 rationale contains 1; case_11 contains the 12-point gap; a number not computed fails | The samples omit these numbers; **judgment** | D13 |
| FR-21 | `analyzed` comparison: recorded `comparison_id` and arm IDs; both arms' primary and secondary with statuses; spend and counts; credit an element only if the comparison isolates it; language: check copy language and audience language setting | `comparisons` | Tests: ab-test_01 (case_01), ab-test_32 (case_32); case_388 (Telugu copy, `en-IN` audience) must not credit the copy alone | Yes: 2 comparisons. Language and the other 94: **No** | D25: emit whenever the case has a recorded comparison that affects the decision, even if the question does not mention it (D30: a delivery in an eligible scope with `reported_on <= as_of`) |
| FR-22 | Pending arm: report both arms; the pending arm's secondary is `pending`, `meets_limit` null; do not fund the edited arm; say which settled result would change the plan | `comparisons`, `allocate` | case_85: ad_174 (70/791 reported 10-24) not visible at `as_of` 10-17; control ad_97 (63/665 = 9.47%) is the only fundable arm | **No** (18) | D17 |
| FR-23 | `proposed` comparison: arms, varied, held_fixed, `decision_rule` naming primary and secondary; with prices add `estimated_cost_usd` (2 x per-arm + fees), `available_for_test_usd` (budget minus rollout), `fits_budget`; `fits_deadline` only if the question states a result date | `comparisons` | case_636: 50 vs 60, fits; case_637: 50 vs 30, does not fit; case_121: 2 x 27 + 6 = 60; test with an invented stated date produces `fits_deadline` | Yes: case_01, 636, 637 (no deadline case) | D7, D22, D25 (propose a test only when the question asks) |
| FR-24 | Creative recommendations: frames at deterministic timestamps (from `video_segment_metrics` when present), vision step, cache, cite timestamp from the video start with window bounds when the portion matters; ad-limit creative rules are hard requirements; unverifiable means not funded | `creative` | Test: case_01 frame at 3.5 s cached and reused (0 new model calls on rerun); a D18 case without a verified frame is not funded | Yes: case_01, 30, 32, 33, 34, 636, 637. D18: **No** | D3, D18. When to emit: D25 (only when the question asks) |
| FR-25 | Peers: link by campaign; benchmark number only if goal, audience and the case's own window match; otherwise idea only; peers never funded | `peers` | Tests: case_46 (clicks-only reference, ineligible scope) not a benchmark; case_68 (different goal) idea only; case_33 peer rejected, idea kept | Idea-only: Yes (case_33). Number path: **No** | D6 |
| FR-26 | "Which breakdown matters": primary metric by region, platform, age band and device over eligible deliveries; name the best-separating dimension; claim a cause only if a comparison isolates it | `breakdown` | Test on case_49: the named dimension is the one with the largest spread, and the rationale carries the numbers | **No** (44) | D20 |
| FR-27 | Evidence references: one per record relied on, `source_id` plus `detail`; every `source_id` exists and is not post-cutoff | `contract` | Validator C16 | Yes | |
| FR-28 | Rationale: short; states fit to goal, budget and secondary limit; names why money is unallocated, any pending capacity (D1), the no-scope-cap note (D12), and any extraction disagreement | `rationale` | Evaluator reasoning check: each stated number matches the computed set; required notes present when the condition holds | Yes (samples are short) | D1, D12, D13, D28 (flag when a wording override was not applied because parser and model disagreed) |
| FR-29 | Row assembly: allocations in rank order, metrics sorted by natural `ad_id` then scope number, compact JSON, rows in request-file order | `contract` | Validator C06, C20; two runs byte-identical (NFR-01) | Order of metrics: samples differ (new rule) | U12 |
| FR-30 | Per-case trace saved under `code/traces/`, a separate file from the D27 recorded-responses file (D32) | `trace` | 500 files after a full run; each lists the retrieved record IDs; grep finds no secret | n/a | |
| FR-31 | Evaluator: three axes (evidence, reasoning, decision) per case; independent re-derivation; the report lists every case flagged for a parser/model disagreement (D28) or for an assumption (D12, D16, D18); `evaluation/evaluation.md` has one verdict per `case_id` with reason and steps | `evaluation/*` | `python code/evaluation/main.py --output output.csv --requests dataset/marketing_requests.csv`: exits 0 and the file has 500 verdict lines; the evaluator fails a deliberately corrupted row (post-cutoff citation, ineligible scope, over-budget) | n/a | |
| FR-32 | Usage report from the final full run: providers and models, calls, input and output tokens, totals, average per request, estimated cost total and per request, per-model breakdown | `usage` | `evaluation/usage_report.md` totals equal the ledger sums; the run that wrote `output.csv` is the run that wrote the report | n/a | |
| FR-33 | Cut-family fallback (D36): a case in a family that is switched off returns allocations `[]`, `unallocated_budget_usd` = `budget_usd`, `[]` in all five `_json` columns, and a rationale saying the family was not analyzed; the evaluator verdict says "not analyzed". The run prints which families used the fallback and how many cases | `main`, `contract`, `evaluation/main.py` | Test: a request forced into the fallback passes `validate_output.py` (0 + budget = budget), its rationale contains "not analyzed", and the evaluator verdict contains "not analyzed"; the run summary lists the count per family | n/a | D36. Overlapping families: `OPEN R5` |

### 3. Non-functional requirements

| ID | Requirement | Module | Acceptance check |
| --- | --- | --- | --- |
| NFR-01 | Reproducibility: two full runs give a byte-identical `output.csv` | all | `python code/main.py ... --out a.csv; python code/main.py ... --out b.csv; cmp a.csv b.csv` |
| NFR-02 | No wall-clock times, random values or unordered iteration in output; every set and dict iterated in sorted order | `contract`, `allocate` | Test: shuffle the input rows, same output; grep for `datetime.now`, `random` |
| NFR-03 | Numbers from code, judgment and text from a model; the model never produces a number that is then used in a decision | `metrics`, `llm` | Test: the allocation function takes no model output except extraction results that passed the two-path check |
| NFR-04 | Cost: tokens and cost recorded per call from the first full run; model calls only for extraction cross-check, creative reading and text. Measure first (D26): run the 37 samples and record tokens and cost per request; the person then sets the caps; no cap is set now | `llm`, `usage` | Usage report exists and sums match; a cap check is added after the person sets the caps |
| NFR-05 | Runtime: wall time of the full run recorded; resumable per case. Measured in the same 37-sample run (D31: cost and tokens measured in the same run; the person sets caps afterwards) | `main` | `--cases` reruns a subset; a killed run resumes without repeating cached calls |
| NFR-06 | Caching: model-call cache and frame-description cache keyed by request hash; a second run with `--offline` makes zero model calls | `llm`, `creative` | Run twice; the second ledger shows 0 new calls and the CSV is identical. Shipping (D27): the recorded model responses (model calls and frame descriptions) go in `code.zip` as ONE clearly named trace file, not a cache folder, separate from the scored per-case traces (D32); the solution README explains it and how to rerun live with an API key; its size is checked when packaging |
| NFR-07 | Secrets: key only from the environment variable `ANTHROPIC_API_KEY` (D34); never in files, logs, traces, CSV | `config`, `llm`, `trace` | Grep over `code/`, traces, `output.csv`, `log.txt` for key-like strings finds nothing; `.env.example` has names only |
| NFR-08 | A failing case stops the run with a list of failed `case_id`s and a non-zero exit; no partial CSV is presented as final | `main` | Inject an exception into one case: exit code != 0, failed ID listed |
| NFR-09 | Tests: every module has a test file; tie and boundary cases included | `tests/` | `pytest code/tests -q` passes; tie tests per D23 (equal ratio, equal outcomes, natural ID order) |
| NFR-10 | Python >= 3.9 and dependencies declared (D33); ffmpeg named as a system dependency; missing ffmpeg makes the creative claim `unverified`, not a crash | `requirements.txt`, `creative` | Test with ffmpeg removed from `PATH`: rows still produced; claim marked unverified |
| NFR-11 | Python 3.9 compatibility | all | Tests run in the 3.9.6 virtual environment; `python -m compileall code` succeeds; grep finds no `match` statement and no `X \| Y` annotation |

### 4. Constraints

| ID | Constraint | Where checked | Acceptance check |
| --- | --- | --- | --- |
| CON-01 | Output contract (section 5) | `validate_output.py` | `python code/validate_output.py output.csv --requests dataset/marketing_requests.csv` exits 0 |
| CON-02 | Cutoff only in the retrieval layer | code review and test | Test: no module under `code/agent/` except `data_access` imports `sqlite3`; `evaluation/independent.py` reads the data itself by design |
| CON-03 | `dataset/` is never modified | test | Hash `dataset/` before and after a full run: equal; `git status dataset/` clean |
| CON-04 | `output.csv` is produced only by the run; never edited | process | README command regenerates it; the final run's usage report timestamp matches |
| CON-05 | `code.zip`: README, entry point, evaluator, tools, prompts, config template, dependency file, scored traces (separate from the recorded-responses file, D32), `evaluation/evaluation.md` and `evaluation/usage_report.md`; no dataset, `.git/`, caches (the single recorded-responses file of D27 is the one exception), venv, `node_modules/`, editor files, old zips, `.env`; no nested zip | packaging script | `python3 -m zipfile -l code.zip`; extract to a clean directory; run the documented command on a copy of the dataset; `output.csv` matches; `--offline` reproduces it without an API key; the size of the recorded-responses file is reported |
| CON-06 | `chat_transcript.zip` contains `log.txt` and `agent-trace.zip` at the root | packaging | `python3 -m zipfile -l chat_transcript.zip` shows exactly those two paths |
| CON-07 | `log.txt`: session start, one entry per user turn, four labels in order, no placeholders | script | A check script finds every `##` entry has `User Prompt:`, `Agent Response Summary:`, `Actions:`, `Context:` in order |
| CON-08 | Do not state the deadline or interview time as verified (D35); name the model only as provisional until the person confirms it after the 37-sample run (D34) | docs | Grep of `code/` and `docs/`: the deadline and interview time appear only in D35, labelled unverified; the README calls the model provisional |
| CON-09 | README gives setup and one command that reproduces `output.csv`, explains comparisons, evaluator, costs, nondeterminism, limitations | README | Fresh-extract run follows the README literally |
| CON-10 | Large submission files at the repo root stay out of version control | `.gitignore` | `git status` shows none of them |

### 5. Output contract as a machine-checkable spec (`validate_output.py`)

Calibration (2026-12-12, one-off script in `/tmp`, not the validator): every structural check below except C03/C04 (37 rows, not 500) and C20 (new rule, 32 of 37 sample rows are not in natural order) passes on `dataset/sample_output.csv`: header equal to `dataset/output.csv`, LF only, no BOM, each `_json` cell byte-equal to its compact re-serialization (`separators=(',',':')`, `ensure_ascii=False`), no newline in any rationale. Optional in the samples: `reference` in creative entries (absent in 2); `spend_usd` and `qualifying_outcomes` in metric entries (absent in 4).

| ID | Check | Fails when |
| --- | --- | --- |
| C01 | File `output.csv` decodes as strict UTF-8; no `\r`; no BOM | any |
| C02 | Header is exactly `case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale` | any difference |
| C03 | Exactly 500 data records when parsed with the CSV reader | count != 500 (parameter `--expect N` for the 37-sample run) |
| C04 | `case_id` values are unique and equal the set in `marketing_requests.csv` | missing, extra or duplicate |
| C05 | Each `_json` cell parses as JSON; top level is an array; every element is an object; `[]` allowed; a cell that is `null` fails | otherwise |
| C06 | Each `_json` cell equals `json.dumps(value, separators=(',',':'), ensure_ascii=False)` of itself; no NaN or Infinity | otherwise |
| C07 | `allocations_json`: each element has exactly `ad_variant_id` (string), `scope` with `scope_id` (string), `allocation_usd` (number, > 0, not boolean); no repeated (ad, scope) | otherwise |
| C08 | Each funded `scope_id` belongs to the case, has `eligible = 1`; each funded ad is a campaign ad (`ad_source = 'campaign'`) of the request's `campaign_id`; the (ad, scope) pair has at least one delivery | otherwise |
| C09 | Per scope: sum of allocations <= scope cap when a cap exists. Per (scope, ad): <= ad cap in effect at `as_of` (D1) | over cap |
| C10 | `unallocated_budget_usd` is a number >= 0; `sum(allocation_usd) + unallocated_budget_usd == budget_usd` exactly (Decimal) | any difference |
| C11 | Each `decision_metrics_json` element has `ad_variant_id`, `scope.scope_id`, `primary` {`name`, `value`, `unit`, `status`}, `secondary` {`name`, `value`, `unit`, `status`, `operator`, `limit`, `meets_limit`}; extras allowed (`spend_usd`, `qualifying_outcomes`, bounds fields) | missing required key |
| C12 | `status` in {`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`}; `meets_limit` in {`true`, `false`, `null`}; `meets_limit` is `null` whenever the secondary status is `pending`, `unavailable` or `partial_window`; true or false only with a non-null value; `primary.name` equals the request `objective`; `secondary.name`, `operator`, `limit` equal the request | otherwise |
| C13 | Every funded (ad, scope) has a metrics entry with `meets_limit = true` and a primary status of `confirmed` or `projected` | otherwise |
| C14 | `creative_recommendations_json`: required `ad_variant_id` (string or null), `element` (string), `proposed_change` (string); optional `reference`, `reason`, `source_id` | missing required key |
| C15 | `comparisons_json`: `status` in {`analyzed`, `proposed`}; `arms`, `varied`, `held_fixed` are lists of strings; `analyzed`: `comparison_id` is an existing `ab_tests` ID, `finding` present; `proposed`: `comparison_id` null, `decision_rule` present; cost fields all present or all absent, `available_for_test_usd == budget_usd - sum(allocations)`, `fits_budget == (estimated_cost_usd <= available_for_test_usd)`; `fits_deadline` boolean only when present | otherwise |
| C16 | `evidence_refs_json`: `source_id` and `detail` non-empty strings; each `source_id` exists in the dataset (families seen in the samples: `case_`, `scope_`, `ad_`, `delivery_`, `outcome-report_`, `secondary-report_`, `ab-test_`, `ad-limit_`, `video-segment_`); report-type sources have `reported_on <= as_of`; limits also `effective_on <= as_of` | unknown ID or post-cutoff source |
| C17 | `rationale` is a non-empty single-line string (own rule: no newline) | otherwise |
| C18 | Allocation and money numbers are finite and printed without exponent; whole dollars print without `.0` in `unallocated_budget_usd` (as in the samples) | otherwise |
| C19 | No two data rows identical; row order follows the request file | otherwise |
| C20 | `decision_metrics_json` sorted by natural `ad_id` number, then scope number (U12, new rule) | otherwise |

Evaluator-only checks (need the independent re-derivation, not the validator): exact-fraction `meets_limit`; shared-cap total (D19); D12 note present; extracted-number agreement; rationale numbers; the usable snapshot (D15).

### 6. Use cases

| UC | Actor and precondition | Main flow | Exceptions | Observable result | Sample |
| --- | --- | --- | --- | --- | --- |
| UC1 case_01 | Agency analyst; `as_of` 06-05, budget 180, cost per outcome, uninstall limit <= 10 | Retrieve scopes and deliveries as of the cutoff; compute cost and rate; drop Boston video (12% > 10%); cap Boston text at $55 (`ad-limit_01`), Seattle video at $110 (scope cap); read the 3.5 s frame; one `analyzed` and one `proposed` comparison | Seattle text secondary pending (the 0/28 row is reported 06-08, after the cutoff) | Allocations 55 + 110, unallocated 15, 4 metric entries, 13 evidence refs | Yes |
| UC2 case_02 | Analyst; the Chicago audience in `scope_35` has `eligible = 0` and looks cheapest | Restrict to eligible scopes `scope_54` (ad_05) and `scope_40` (ad_04) | ad_02 in `scope_54` (19.23%) and ad_05 in `scope_40` (20%) fail the 8% limit | 77 + 77, unallocated 17 | Yes |
| UC3 case_13 | Analyst; Northeast options fail or are pending; West Coast reports arrive after the deadline | Evaluate eligible scopes; nothing passes with confirmed evidence | Pending is not a pass; `ad_56` settles 01-20, after `as_of` 01-19 | `[]` allocations, unallocated 200, rationale names what would change the plan | Yes |
| UC4 case_16 | Analyst; one ad cap and a shared London scope cap | Rank passing placements by cost; fund ad_69/`scope_93` 30 (ad cap), ad_70/`scope_121` 89, ad_70/`scope_93` 45 (rest of 75) | ad_68/`scope_121` passes but its scope is full | 30 + 89 + 45, unallocated 36, order = rank order | Yes |
| UC5 case_12 | Analyst; `net_value`, value $26, budget 125 | Net per dollar: Midwest ad_53 5.39, Northeast ad_53 4.70; fund 75 then 50 | ad_51 fails the 13% limit; ad_52 pending; settled rows after `as_of` ignored | 75 + 50, unallocated 0, rationale states the per-dollar comparison | Yes |
| UC6 case_03 | Analyst; `max_confirmed_outcomes`; Twin Cities eligible with cap 0 | Rank by outcomes among passing placements: ad_06 (15, 4.17%) in `scope_76`, size 73 | ad_08 has most outcomes but 4/23 fails; question asks tolerable late orders: floor(6% x 23) = 1, stated in the rationale | 73, unallocated 112 | Yes (the tolerable count is not in the sample) |
| UC7 case_636 / case_637 | Analyst; priced test ($25 per arm), signed ad cap 90 or 120 | Fund ad_139 to its ad cap; estimated test cost 50 vs balance 60 or 30; proposed comparison with cost fields | ad_142 cheaper but fails 6%; no stated result date, so no `fits_deadline` | 90 and 120 allocated; `fits_budget` true and false | Yes |
| UC8 case_59 | Analyst; finance-terms reservation, incentive $0.55, budget 135 | Parse contribution from `ad_limits.reason`; project floor(price x outcomes / spend); net = projected x (contribution - incentive) - price; book the better block or nothing | "Next-cycle" contribution row is effective after `as_of`; replacement outcome (120, reported 07-25) invisible; ineligible Ho Chi Minh City scope has more outcomes | ad_101 for 135 (net 46.65), unallocated 0; primary status `projected` | **No** |
| UC9 case_54 / case_63 | Analyst; indivisible blocks ($150, $71), budget 160; case_63's scope has no cap | Project each block, check the secondary on settled history, book at most one block if price <= budget and <= scope cap | Block above the budget or cap rejected; NULL cap (case_63): only budget and ad cap bound it, rationale says no scope cap was available | One block or all 160 unallocated | **No** |
| UC10 case_85 | Analyst; A/B in Colorado; treatment secondary pending at `as_of` | Report both arms: control $5.68 per order, 9.47%; edit $3.24 per order, secondary `pending`; fund the control; state that a settled edit result under 10% would change the plan | The settled 70/791 = 8.85% is reported 10-24, after `as_of` 10-17 | `analyzed` comparison with a pending arm; edit not funded | **No** |

### 7. Requirements with no worked sample

FR-04, FR-05, FR-07, FR-12, FR-14, FR-15, FR-16, FR-17, FR-22, FR-26; partly FR-09 (NULL cap), FR-18 (all but prices), FR-19 (projected, bounds), FR-21 (94 of 96 comparisons, language), FR-24 (D18), FR-25 (numbers); UC8, UC9, UC10. About 190 scored requests sit in these families (F2 40, F7 18, F9 20, F10 18, F12 26, F1 44, plus language, bounds and multi-snapshot cases). For each, the evaluator re-derives the answer from the data and the question text, and the README says so (L6, L8).

### 8. Blocking questions resolved, and residual open points

| Was | Decision | Recorded in |
| --- | --- | --- |
| Q1 ties | More confirmed outcomes, then natural ad ID, then scope number (exact fractions) | D23 |
| Q2 non-pass evidence | Never fund a pending secondary or a pending or zero primary count | D24 |
| Q3 emission | Tests and creative only when asked; `analyzed` comparison whenever a recorded comparison affects the decision | D25 |
| Q4 cost and runtime | Measure cost per request on the 37 samples first; the person sets the caps | D26 |
| Q5 cache | One clearly named file of recorded model responses in `code.zip` | D27 |
| Q6 wording | Wording wins only if parser and model agree; else default plus flag | D28 |

Residual points (all resolved 2026-12-12):

| Was | Decision | Recorded in |
| --- | --- | --- |
| R1 different-window secondary rows | Not established (`meets_limit` null), not funded | D29, superseded by D37 (2026-12-13) |
| R2 meaning of "affects the decision" | A delivery in an eligible scope with `reported_on <= as_of` | D30 |
| R3 runtime cap | Measure cost and tokens in the 37-sample run; the person sets caps afterwards | D31 |
| R4 traces vs recorded responses | Two separate files | D32 |

Open point:

| R | Open point | What the data says | My recommendation |
| --- | --- | --- | --- |
| R5 | A case can match more than one family (my family counts in `docs/data_guide.md` overlap). If one of its families is cut under D36, does the whole case fall back? | The counts in `docs/data_guide.md` come from text patterns and overlap; the exact overlap per case has not been measured | Yes: the whole case falls back, because a partly analyzed case could fund a wrong plan. Needs your answer |

