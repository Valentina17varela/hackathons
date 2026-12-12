# Decisions

Updated 2026-12-12. Every rule below was decided by the person (D15-D22 are the recommendations that the person accepted). **Nothing is implemented yet.** "Open assumption" means the data does not settle it. Not yet supplied by the person: O2 (scoring-time model and provider) and O3 (official URL and deadline); do not state either until they are pasted from the official page.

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
| Secondary window | Reference window = the one named by the metric, brief or question; else the metric's most common `window_days`. Shorter row: `partial_window`, `meets_limit` null. Longer or different: not comparable. Affects 7 metrics (49 rows) |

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
| L10 | Scoring model and deadline unverified (O2, O3) | The person supplies them |

## Interview notes (concrete cases)

- **Sizing (D9).** Statement silent; all 37 samples fill winners to the cap. `case_01`: Seattle video $110 (scope cap), Boston text $55 (ad cap below the $70 scope cap), $15 unallocated. `case_16`: the scope cap is shared (30 + 45 = 75). `case_26`: the budget binds (last placement gets the $50 remainder). Weak point: L1.
- **Cutoff.** `case_01`: `secondary-report_05` (0 of 28, reported 06-08) is after `as_of` 06-05 and would make Seattle text look perfect. Same in `case_12` and `case_03`.
- **Primary vs secondary.** `case_01`: Boston video is cheapest ($6) but 12% uninstalls fails the 10% limit; Boston text ($9, 4%) is funded. `case_03`: ad_08 has the most outcomes (19) but fails at 4/23 = 17.39% against 6%; ad_06 passes at 4.17%.
- **Unallocated.** `case_13`: nothing of $200 is funded (Northeast fails or is pending; West Coast reports arrive after the deadline).
- **Question-text inputs.** `case_36` and `case_532` differ only in one contribution amount; extraction decides the answer.
