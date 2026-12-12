# Phase 1 research

All numbers below come from read-only queries on `dataset/` (run 2026-12-12). `Current` = what the data/samples show. `Proposed` = my suggestion, not built.

## 1. SQLite schemas

| DB | Table (rows) | Key columns | Date column(s) | Notes |
| --- | --- | --- | --- | --- |
| `case_scopes` | `case_scopes` (1239) | PK `scope_id`; `case_id`, `country, region, audience, platform, channel, device, os, language, age_band`, `eligible` (0/1), `max_spend_usd` | none | 45 rows have `case_id`/`eligible`/`max_spend_usd` NULL = peer scopes (CHECK enforces all-three-null). 726 eligible, 468 ineligible. |
| `ad_limits` | `ad_limits` (792) | PK `limit_id`; `scope_id`, `ad_id`, `max_spend_usd`, `remaining_capacity` (at least one non-null) | `effective_on`, `reported_on` | 68 rows have `effective_on > reported_on` (limit announced before it applies). `reason` is free text. |
| `ads` | `ads` (221) | PK `ad_id`; `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source` (`campaign`/`peer`), `brand` | none | 207 campaign, 14 peer. Empty `media_path` = text-only. |
| `delivery_report` | `delivery_report` (2155) | PK `delivery_id`; `scope_id`, `ad_id`, `impressions, clicks, interactions, video_starts, spend_usd` | `delivery_date` (when it ran, **not** publication) | `video_starts` NULL for non-video ads. |
| `outcome_reports` | `outcome_reports` (4571) | PK `report_id`; `delivery_id`, `event`, `stage` (`funnel`/`outcome`), `count`, `measurement_definition` | `reported_on`, `settles_on` | `settles_on` set => `count` NULL (pending). 62 pending rows. UNIQUE(delivery, event, reported_on), so one delivery can have several snapshots. |
| `secondary_reports` | `secondary_reports` (2193) | PK `report_id`; `delivery_id`, `metric`, `numerator`, `denominator`, `window_days` | `reported_on`, `settles_on` | NULL numerator + `settles_on` = pending. A later row with the same (delivery, metric) holds the settled value. Windows: 7d (502), 3d (1660), others few. |
| `ab_tests` | `ab_tests` (210) | PK (`comparison_id`, `arm_id`, `delivery_id`); `assignment_method`, `changed_element`, `held_fixed` | `reported_on` | 98 comparisons. Arm design is free text; one arm may span several deliveries. |
| `video_segment_metrics` | `video_segment_metrics` (594) | PK `segment_report_id`; `delivery_id`, `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks` | `reported_on` | Segment times are ms from the start of the original video. |

### Answer to open point 1: publication date used for `as_of`

| Table | Cutoff column | Evidence |
| --- | --- | --- |
| `outcome_reports`, `secondary_reports`, `ab_tests`, `video_segment_metrics` | `reported_on <= as_of` | Post-cutoff rows exist in the 500 requests: 54 outcome, 11 secondary rows (0 ab_tests, 0 video). |
| `ad_limits` | `reported_on <= as_of` **and** `effective_on <= as_of` (Proposed: need both) | 184 limit rows fail one of the two tests across the 500 cases. Rule for `effective_on > as_of` is unconfirmed; decide and log it. |
| `delivery_report` | `delivery_date` | No delivery in the 500 cases has `delivery_date > as_of`, so this filter is a no-op today but still cheap to enforce. |
| `case_scopes`, `ads` | none | Static. |

Corollary: for a given (delivery, metric) take the **latest row with `reported_on <= as_of`**. Never "latest row overall" (see the case_01 trap below).

### Request-file profile (`marketing_requests.csv`, 500 rows)

| Column | Values seen |
| --- | --- |
| `objective` | `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30. Not all are "cheapest wins". |
| `secondary_operator` | `<=` 490, `>=` 10. (Answers open point 2: the `>=` rows are shares/rates that must stay high, e.g. limits of 80-88.) |
| `outcome_value_usd` / `incentive_cost_usd` | filled in 36 / 10 rows; likely needed for `net_value`. |
| `as_of` | 2026-01-13 to 2026-12-20. |
| `decision_deadline` | never blank. |

## 2. case_01 mapped field by field

Request: `as_of 2026-06-05`, `decision_deadline 2026-06-07`, `budget_usd 180`, `cost_per_outcome`, success event `first_fulfilled_attributed_app_order`, secondary `seven_day_uninstall_rate <= 10`. Brief `campaign_03` (Starbucks): total $580, testing allowance $280, decision within 48h of cutoff.

Records for case_01 (all `reported_on <= 2026-06-05` unless flagged):

| Delivery | Scope | Ad | Spend | Orders (outcome) | Cost/order | Uninstalls (secondary) | Rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| delivery_01 | scope_110 Boston | ad_13 video | $72 | 12 (outcome-report_02) | 72/12 = **6.00** | 3/25 (secondary-report_01) | **12.0%** fails |
| delivery_02 | scope_110 Boston | ad_12 text | $72 | 8 (outcome-report_04) | 72/8 = **9.00** | 1/25 (secondary-report_02) | **4.0%** passes |
| delivery_03 | scope_29 Seattle | ad_13 video | $90 | 15 (outcome-report_06) | 90/15 = **6.00** | 1/30 (secondary-report_03) | **3.33%** passes |
| delivery_04 | scope_29 Seattle | ad_12 text | $90 | 9 (outcome-report_08) | 90/9 = **10.00** | numerator NULL, denominator 28, `settles_on 2026-06-08` (secondary-report_04) | pending |

| Output field | Value in `sample_output.csv` | Rule / source that produced it |
| --- | --- | --- |
| `case_id` | `case_01` | Request row. |
| `allocations_json` | ad_12 / scope_110 / $55; ad_13 / scope_29 / $110 | **ad_12 Boston $55**: ad_13 Boston is cheaper ($6) but 12% > 10% limit, so excluded; ad_12 passes (4%). Capped by `ad-limit_01` (`max_spend_usd 55` for scope_110 + ad_12, effective 06-05) which is below scope max $70. **ad_13 Seattle $110**: best passing option ($6, 3.33%); capped by `scope_29.max_spend_usd = 110`. ad_12 Seattle not fundable: secondary pending. |
| `unallocated_budget_usd` | 15 | 180 − 55 − 110. Remaining $15 has no supported home: Boston ad_13 fails limit, Boston ad_12 at its ad cap, Seattle at its scope cap, Seattle ad_12 pending. Rule: unsupported spend stays unallocated. |
| `decision_metrics_json` | 4 entries (every ad × scope pair in play) | Primary `cost_per_outcome` = spend ÷ qualifying outcome, per delivery, `confirmed`. Secondary = numerator ÷ denominator ×100, 2 decimals (3.33), `operator`/`limit` copied from the request (`<=`, 10), `meets_limit` true/false. Seattle ad_12: `value null`, `status pending`, `meets_limit null`. |
| `creative_recommendations_json` | ad_13 "video opening", ref `00:03–00:04`, source `video-segment_02` | `video_segment_metrics` for delivery_03 (Seattle video). CTA clicks per playback at segment start: 0-3s 14/1180 = 1.2%; **3-4s 36/690 = 5.2%**; 4-7.8s 15/580 = 2.6%; 7.8-10.0s 8/431 = 1.9%. The 3-4s window has the strongest CTA response, so test moving it to the opening. The content claim (phone shot + "Order ahead in the app") is not in the DB; I verified it from the video frame at 3.5s (gap 4). |
| `comparisons_json` [0] | `analyzed`, `ab-test_01`, arm_01 vs arm_02 | `ab_tests` rows: arm_01 = delivery_01 (video), arm_02 = delivery_02 (text); `changed_element` = video vs text only; `held_fixed` = copy, CTA, offer, audience, placement, dates, arm spend. Finding restates both arms' primary and secondary. The arms are isolated, so the video attachment gets credit for cheaper orders and for more uninstalls. |
| `comparisons_json` [1] | `proposed`, `comparison_id null`, "current opening" vs "order ahead shown first" | Test not in the data. Opening-shot hypothesis from video-segment_02. `decision_rule` names both primary and secondary. No test prices in the request, so no `estimated_cost_usd`/`fits_budget`; the deadline (06-07) is for the booking, not a test result, so no `fits_deadline`. |
| `evidence_refs_json` | 13 refs | One ref per record relied on: the request (`case_01`), comparison, 4 outcome reports, 4 secondary reports, the ad limit, the scope cap, the video segment, and a delivery row. `source_id` = table row ID; `detail` = the claim. Not every row read is cited (funnel rows and peers omitted). |
| `rationale` | 4 sentences | Boston text chosen over cheaper video (limit). Seattle text report arrives Jun 8, after cutoff **and** after the Jun 7 deadline. Keep Seattle video; test order-ahead opener. |

### Traps this one case exposes

| Trap | What happened | Rule it tests |
| --- | --- | --- |
| Post-cutoff snapshot | `secondary-report_05` (reported 06-08, 0/28) would make Seattle text look great at 0%. Hidden by `as_of`. Using it would flip the answer. | `as_of` in the retrieval layer; latest-row-as-of, not latest row. |
| Cheapest fails limit | Boston video $6 but 12% uninstall. | Primary only among options that pass the secondary. |
| Two different caps | Scope cap (110) and ad cap (55) bind in different places; ad cap < scope cap in Boston. | Take the min of applicable limits. |
| Budget not spent | $15 unallocated. | "Unallocated beats unsupported". |
| Pending ≠ pass | Seattle text `meets_limit null`. | Status vocabulary. |
| Budget scopes | Request budget $180 vs brief $580 / $280 testing. Sample used the $180. | See open question 3. |

### Gaps and doubts

| # | Item | Status |
| --- | --- | --- |
| 1 | Allocation sizing: why exactly $110 (= cap) in Seattle, not less? Sample fills to the cap when evidence supports. Is that a rule (fill best option to its cap, then next best) or a judgment? 6 other samples needed to confirm. | Unconfirmed |
| 2 | `ad-limit_01.remaining_capacity = 12`: unit unclear (orders? installs?). $55 / $9 ≈ 6 orders fits under 12 either way; its role elsewhere is unknown. | Unconfirmed |
| 3 | Sample `creative_recommendations_json` has extra keys `reason`, `source_id` that `output_json.md` does not list. | Format question: allowed or not? |
| 4 | Video content at 00:03–00:04. **Resolved 2026-12-12:** ffmpeg 9.1 installed by user; frame at 3.5s of `media/starbucks/scheduled-pickup-1094349916323568.mp4` (10.005s long) shows a hand holding a phone, on-screen text "Order ahead in the app". Frame at 1.0s: "Coffee break? We've got you." (woman holding a drink). Frame at 6.0s: "Pick the time that works for you" with a pickup-time picker. Sample claim matches the video. | Resolved (frame extraction works; build agent can reuse `ffmpeg -ss <t> -i <mp4> -frames:v 1`) |
| 5 | Metric entries order in the sample is not sorted (ad_13/110, ad_12/110, ad_13/29, ad_12/29). Whether the evaluator cares is unknown. | Low risk |
| 6 | `video-segment_471/472` have IDs far from 01/02 but belong to the same delivery. Don't assume ID adjacency means completeness. | Note |
| 7 | How peer ads/scopes (45 scopes with NULL `case_id`) link to a case: via `ads.campaign_id` probably; not yet verified. | To check |

## 3. Glossary

| Term | Meaning here |
| --- | --- |
| Case | One row in `marketing_requests.csv`; one plan to output. |
| Campaign / brief | One of 30 clients; `campaign_briefs/*.md` holds goal, audience, qualifying outcome, total budget, testing allowance, decision deadline. |
| Ad / ad variant | A creative version (`ad_id`) with copy, CTA, optional media. Output calls it `ad_variant_id`. |
| Scope | A bookable placement slot: country/region/audience/platform/channel/device/language/age (`scope_id`). Client scopes carry `eligible` and `max_spend_usd`. |
| Delivery | One ad running in one scope on one date, with impressions, clicks, spend (`delivery_id`). Reports hang off delivery IDs. |
| Delivery dimension | Where/when/to whom an ad ran (region, age band, platform, device…). Decides **where to invest**. |
| Creative tag | What viewers saw/heard (image object, video opening, headline, CTA). Decides **what to keep or test**. |
| Primary metric | The `objective` to optimize: `cost_per_outcome`, `net_value` or `max_confirmed_outcomes`. |
| Qualifying outcome / success event | The client-defined end result (`success_event`), counted per the brief's definition and windows. |
| Funnel vs outcome stage | `funnel` = intermediate steps (installs, clicks); `outcome` = the qualifying event. |
| Secondary metric / limit | The metric to protect, with operator and limit (`<=` 490 requests, `>=` 10). `meets_limit` true/false/null. |
| `as_of` | Evidence cutoff. Records reported after it do not exist for the case. |
| `decision_deadline` | Date by which the booking decision is needed. A test result due after it cannot inform that decision. |
| Pending | A report exists but its count is not yet settled (`count`/`numerator` NULL, `settles_on` set). |
| Partial window | Value covers part of the measurement window (e.g. 3 of 7 days). |
| Settled | Result final for its window. Maps to status `confirmed`. |
| Arm | One side of an A/B comparison; may span several deliveries. |
| Comparison | A recorded A/B test (`ab_tests`); `analyzed` if completed, `proposed` if suggested. |
| Isolated change | The comparison changes only one element; only then credit that element. |
| Peer ad | Ad from a similar company (`ad_source = 'peer'`, 14 ads). Benchmark only when goal, audience and window match. |
| Ad limit | Ad-specific spend cap or remaining fulfillment capacity (`ad_limits`). |
| Scope cap | `case_scopes.max_spend_usd` on an eligible client scope. |
| Unallocated budget | Budget minus rollout allocations only; test costs excluded. |
| Evidence ref | Source ID + a note on what that record supports. |

## 4. What the evaluation does not measure (Current understanding)

- Whether the model really looked at the image/video (no ground truth in the DBs beyond segment metrics).
- Quality of the rationale prose beyond what the rubric checks.
- Efficiency of allocation beyond constraints (no "regret vs optimal" score is documented).
- Hidden judge criteria are unknown; the samples are the only worked evidence.
