# Decision log

Format: decision, reason, rejected alternative, risk, verification. `Status` says whether the decision is already enforced in code. Decisions are the person's (D1-D6, 2026-12-12). Evidence notes marked "Checked" are my read-only queries on `dataset/` the same day.

| ID | Topic | Status |
| --- | --- | --- |
| D1 | `ad_limits` cutoff and selection | Decided. Not yet implemented. |
| D2 | Allocation sizing (fill-to-cap) | Decided to test; **result pending** (see D2). |
| D3 | Video inspection | Decided. Not yet implemented. ffmpeg verified working. |
| D4 | `remaining_capacity` | Decided as open assumption. |
| D5 | Contract extras | Decided. Not yet implemented in validator. |
| D6 | Peer ads | Decided. |

## D1. `ad_limits` cutoff

**Decision.** A limit row counts only if `reported_on <= as_of` AND `effective_on <= as_of`. Rows with `effective_on > as_of` are excluded from allocation caps. For several rows on the same `(scope_id, ad_id)`, use the latest one in effect at `as_of`; do not sum. If `decision_deadline >= effective_on` of an excluded row, mention the pending capacity in the rationale but do not allocate to it.

**Reason.** Excluded rows only raise capacity, so ignoring them can under-fund but never overspend.

**Rejected.** Count rows at `decision_deadline` instead of `as_of`. Rejected because it uses information the cutoff rule (`problem_statement.md`: "Base today's allocation on the evidence available by `as_of`") says does not exist yet, and it could overspend if the capacity slips.

**Risk.** Under-funding when the extra capacity is real and arrives before the deadline. Mitigation: the rationale mentions it.

**Checked.** 68 rows have `effective_on > reported_on`, announced 3, 4 or 5 days ahead (10/42/16 rows). Reasons are not all "Next release": 34 are "Next allocation window after the current booking closes" and 34 are "Next release for ..." (17 texts x 2). Compared with the earlier row on the same pair: 51 raise the cap, 17 equal, **0 lower it**, so the "only raises" premise holds in this dataset. 194 `(scope, ad)` pairs have more than one row; no pair has two rows with the same `effective_on`, so "latest in effect" is unambiguous.

**Acceptance (to build).** Unit test: a row with `effective_on = as_of + 1 day` is ignored; a row with `effective_on = as_of` is applied; a row with `reported_on = as_of + 1 day` is ignored; two rows on one pair, both in effect, pick the later `effective_on` and do not sum.

## D2. Allocation sizing: "fill to cap"

**Decision.** Test the rule on 5-6 more sample cases before adopting it: mostly cases where a scope cap or ad cap binds, plus 1-2 where budget does not bind (to see unallocated money). The rule must reproduce the sampled amounts, or each difference goes into `docs/sample_diffs.md` as a judgment call. Do not adopt a rule that contradicts `problem_statement.md` just to match samples.

**Current candidate rule (from case_01 only).** Fund passing options in order of primary metric, each up to `min(scope cap, ad cap, remaining budget)`; leave the rest unallocated.

**Status.** Not yet compared. Result goes here and in `docs/sample_diffs.md`.

**Note found while checking (affects D2 sample choice).** Only **one** `ad_limits` row has `remaining_capacity > 0` in the whole database: `ad-limit_01`, which is case_01 itself (12). So "cases with positive remaining_capacity" gives no extra sample beyond case_01. Pick the other cases by binding scope cap / ad `max_spend_usd` instead.

## D3. Video inspection

**Decision.** Use ffmpeg to extract frames at deterministic timestamps, chosen from `video_segment_metrics.sqlite` when it has ranges for that delivery; then a vision step reads the frames. Cache frame descriptions by `(media file, timestamp)` for reproducibility and low cost. Cite timestamps from the start of the original video. Images (`.jpg`) go straight to the vision step. Document ffmpeg as a dependency in the README.

**Reason.** Creative claims must cite exact timestamps or details; segment metrics point to which windows matter; caching removes one source of nondeterminism and cost.

**Checked.** ffmpeg 9.1 installed. On `scheduled-pickup-1094349916323568.mp4` (10.005 s), the 3.5 s frame shows a phone and "Order ahead in the app", matching `sample_output.csv` case_01 at 00:03-00:04.

**Risk.** Vision output may vary between runs; cache key and temperature 0 mitigate. ffmpeg missing on the grader machine; README must state it, and the agent should fall back to segment metrics only and mark the creative claim unverified.

**Acceptance (to build).** Same inputs on two runs produce identical cached descriptions; a cache hit makes no model call.

## D4. `remaining_capacity`

**Decision (open assumption).** Unit is not defined in the data. Read as fulfillment units (orders/stock/slots), not dollars. `remaining_capacity = 0` blocks spend. For a positive value, the dollar cap is `max_spend_usd`; convert capacity to dollars only when a reliable cost per outcome exists.

**Checked.** 18 rows have a non-null `remaining_capacity`: 17 have `0` together with `max_spend_usd = 0`; 1 has a positive value (12, `ad-limit_01`). 4 more rows have `max_spend_usd = 0` with NULL capacity. 774 rows have NULL capacity.

**Risk.** If the unit is dollars or something else, the positive-value case is misread. Impact is small: one positive row exists. Flag in README limitations.

## D5. Contract extras

**Decision.** Extra keys such as `reason` and `source_id` in `creative_recommendations_json` are allowed (`sample_output.csv` uses them; the problem statement allows added fields). Keep the keys in `dataset/output_json.md`; add only extras the samples use. `validate_output.py` accepts these extras but still checks the required keys.

**Risk.** An evaluator that rejects unknown keys. Mitigation: only samples' extras.

**Acceptance (to build).** Validator passes a row with the extras, fails a row missing `element` or `proposed_change`.

## D6. Peer ads

**Decision.** Link peer ads to a case through `ads.campaign_id = request.campaign_id` with `ad_source = 'peer'`. Peer scopes have `case_id` NULL and `eligible` NULL, so they are benchmark-only and never receive an allocation. Use a peer benchmark only when goal, audience and measurement window are comparable (`problem_statement.md`).

**Checked.** 14 peer ads; all 14 carry a `campaign_id` that appears in the requests. 45 peer deliveries sit in 45 scopes, all with `case_id` NULL; no peer delivery appears in a client scope.

**Acceptance (to build).** No allocation row ever references a scope with `eligible` NULL; each peer benchmark cites its goal/audience/window comparison.

## Still open (not yet decided)

| # | Question |
| --- | --- |
| O1 | Request `budget_usd` vs brief total budget / testing allowance: which governs rollout and which governs tests? case_01 used the request's $180. |
| O2 | Product-agent model/provider and API key at scoring time (usage report, cost, reproducibility). |
| O3 | Official challenge URL and deadline. |
