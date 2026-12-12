# Data guide

Understanding of the data, the cutoff rules, the question types and the worked examples. Numbers come from read-only queries on `dataset/` (2026-12-12). Rules are in `decisions.md`; the output contract is in `problem_statement.md` and `dataset/output_json.md`.

## 1. Tables and how they join

| File | Rows | Key columns | Cutoff column |
| --- | --- | --- | --- |
| `marketing_requests.csv` | 500 (37 in the sample file, none overlap) | `case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, secondary metric, operator and limit | the `as_of` itself |
| `case_scopes` | 1,239 (726 eligible, 468 ineligible, 45 peer) | `scope_id`, `case_id`, `eligible`, `max_spend_usd` | none (static) |
| `ad_limits` | 792 | `scope_id`, `ad_id`, `max_spend_usd`, `remaining_capacity`, `reason` | `reported_on` and `effective_on`, both `<= as_of` |
| `ads` | 221 (207 campaign, 14 peer) | `ad_id`, `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source` | none |
| `delivery_report` | 2,155 | `delivery_id`, `scope_id`, `ad_id`, `spend_usd`, `delivery_date` | `delivery_date` (no-op today; enforce anyway) |
| `outcome_reports` | 4,571 | `delivery_id`, `event`, `stage` (funnel/outcome), `count`, `measurement_definition` | `reported_on <= as_of` |
| `secondary_reports` | 2,193 | `delivery_id`, `metric`, `numerator`, `denominator`, `window_days` | `reported_on <= as_of` |
| `ab_tests` | 210 rows, 98 comparisons (all two-arm) | `comparison_id`, `arm_id`, `delivery_id`, `changed_element`, `held_fixed` | `reported_on` |
| `video_segment_metrics` | 594 | `delivery_id`, `segment_start_ms`, `segment_end_ms`, `cta_clicks` | `reported_on` |

Join path: request `case_id` -> `case_scopes`; `scope_id` -> `delivery_report`; `delivery_id` -> reports; `ad_id` -> `ads`; `campaign_id` -> brief in `campaign_briefs/`.

**Cutoff.** Take the latest row with `reported_on <= as_of`, never the latest row overall. In the scored cases 54 outcome rows and 11 secondary rows are after `as_of`. Enforce it in the retrieval layer.

## 2. What the requests look like

- Objectives: `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30. Secondary operator: `<=` 490, `>=` 10 (3 scored requests sit exactly at the limit).
- `net_value` splits into 36 with `outcome_value_usd` (26 or 42), 10 with `incentive_cost_usd` (finance-terms reservations), 6 with the contribution only in the question text.
- Budgets 120 to 215 (median 140). Test prices ($20 to $32 per arm; 6 with a $6, $12 or $16 setup fee) are in the question text, not in a column.

## 3. Question families (500 questions, 15 families)

| Family | What it asks | Rule |
| --- | --- | --- |
| F1 breakdown (44) | Allocate and explain which dimension matters | D20 |
| F2 minimum evidence (40) | "At least N confirmed outcomes before funding" | D16 |
| F3 past report benchmark (38) | Is a reference delivery comparable? 57 requests name a reference extract: 40 are the client's own delivery, 17 are peer deliveries | D6 |
| F4 plain optimization (70) | Core allocation | D1, D9, D14 |
| F5 performance deck (34) | Allocate from delivery-level evidence, not the deck's label. The "across two delivery records" claim is false in all 34 (only one delivery exists) | D9 |
| F6 credit an edit (30) | What can we claim and where to repeat it; all 30 have an A/B comparison | Credit an element only when a comparison isolates it |
| F7 A/B report (18) | Apply the edit? | D17 |
| F8 settled zero (20) | Follow-up test only if the settled count is zero | Status mapping |
| F9 creative rules in limits (20) | Which ad complies? | D18 |
| F10 shared caps (18, plus 16 split questions with a proposed test and no prices) | Cap across several ads, dated in text | D19 |
| F11 priced tests (14) | Rollout first, then test cost = 2 x per-arm + fee against the balance after rollout | D7, D10, D22 |
| F12 contribution terms (26) | Net value, reservations, blocks | D10, D11 |
| F13 creative inspection (30) | Cite timestamp, image detail or copy line; 8 depend on which portion played (`case_638`: "top 76% of the image") | D3 |
| F14 language comparisons (8) | Check copy language and audience language setting | Do not credit the copy alone |
| F15 uncertainty bounds (2) | Best case, worst case, tolerable misroutes | D13, D21 |

## 4. Worked examples

### case_01 (Starbucks, `cost_per_outcome`, the full field map)

Request: `as_of` 2026-06-05, deadline 06-07, budget $180, event `first_fulfilled_attributed_app_order`, secondary `seven_day_uninstall_rate <= 10`. Brief `campaign_03`: total $580, testing allowance $280 (the brief's budget is context only, D7).

| Delivery | Scope | Ad | Spend | Orders | Cost/order | Uninstalls | Rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| delivery_01 | scope_110 Boston | ad_13 video | $72 | 12 | $6.00 | 3/25 | 12.0% fails |
| delivery_02 | scope_110 Boston | ad_12 text | $72 | 8 | $9.00 | 1/25 | 4.0% passes |
| delivery_03 | scope_29 Seattle | ad_13 video | $90 | 15 | $6.00 | 1/30 | 3.33% passes |
| delivery_04 | scope_29 Seattle | ad_12 text | $90 | 9 | $10.00 | NULL/28, settles 06-08 | pending |

| Output field | Value | Why |
| --- | --- | --- |
| `allocations_json` | ad_12/scope_110 $55; ad_13/scope_29 $110 | Boston video is cheaper but fails the limit. ad_12 Boston is capped at $55 by `ad-limit_01` (below the $70 scope cap). Seattle video takes its scope cap $110. Seattle text is pending, so not fundable |
| `unallocated_budget_usd` | 15 | 180 - 55 - 110; nothing else is supported |
| `decision_metrics_json` | 4 entries | Primary = spend / outcomes, `confirmed`. Secondary = numerator / denominator x 100 with operator, limit, `meets_limit`. Seattle text: value null, `pending`, `meets_limit` null |
| `creative_recommendations_json` | ad_13 "video opening", `00:03-00:04` | `video_segment_metrics`: CTA clicks per playback 5.2% in 3-4s against 1.2%, 2.6%, 1.9% elsewhere. The content ("Order ahead in the app" on a phone) was confirmed from the frame at 3.5 s |
| `comparisons_json` | one `analyzed` (video vs text, Boston), one `proposed` (opening scene, Seattle) | The analyzed one restates both arms' primary and secondary. The proposed one has a `decision_rule`; no prices, so no cost fields; the 06-07 deadline is for booking, not a test result |
| `evidence_refs_json` | 13 refs | One per record relied on (request, comparison, 4 outcome and 4 secondary reports, ad limit, scope cap, video segment, delivery) |

### case_12 and case_03 (other objectives)

- **case_12 (Barnes & Noble, `net_value`, value $26, budget $125).** Net value = value x outcomes - spend. Ranking is by net value per dollar: Midwest ad_53 at $5.39 per dollar gets its cap $75; Northeast ad_53 at $4.70 gets the remaining $50 (below its cap 89). Ranking by absolute net value would reverse it. Trap: settled secondary rows `secondary-report_209` and `_218` are after `as_of`.
- **case_03 (Target, `max_confirmed_outcomes`, budget $185).** Chicago scope_76 (cap 73): ad_08 has the most outcomes (19) but fails at 4/23 = 17.39% against 6%; ad_06 (15 outcomes, 4.17%) gets $73. Twin Cities scope_115 is eligible but its cap is $0. $112 unallocated. The question also asks for the tolerable late orders: 1 (D13). Trap: ad_11's settled rows are reported 12-12, after `as_of` 12-11.

### Finance-terms reservation (case_59, CHAGEE, 10 scored requests, no sample)

1. Reservation price per ad = `ad_limits.max_spend_usd` ("Signed account finance terms for this full $135 booking").
2. Contribution per order is parsed from `ad_limits.reason` ($9.20 and $6.30); the later "Next-cycle finance revision" row is effective after `as_of` and ignored (D1).
3. Projected outcomes = floor(price x historical outcomes / historical spend), exact: ad_101 floor(21.09) = 21; ad_102 floor(28.998) = 28.
4. Net = projected x (contribution - incentive) - price: ad_101 21 x 8.65 - 135 = 46.65; ad_102 28 x 5.75 - 135 = 26.00. Both pass the 8% limit.
5. Book ad_101 for $135 (all or nothing, D11); if neither net is positive, allocate nothing.

Trap: `outcome-report_1669` (120, "signed review replacing the cumulative snapshot", reported 07-25) is after `as_of` 07-24.

### Indivisible blocks (case_54, Samsung, 10 scored requests, no sample)

Blocks of $150 (ad_41) and $71 (ad_42) against a $160 budget and a $160 scope cap. Book at most one complete block at its signed amount; rank by floor(price x outcomes / spend); check the secondary limit on the settled historical rate. `case_63`'s scope has a NULL cap (D12).

### Outcome snapshot patterns (167 of 2,113 delivery-event pairs have several snapshots; none in the samples)

| Pattern | Visible at `as_of` | Usable value |
| --- | --- | --- |
| Cumulative, then "Final attributed outcome for the randomized placement pilot" (60 cases) | Both in all 60 | the final row (`case_71`: 108, then 51) |
| "Qualification review still open" (count NULL), then "Final unique qualifying outcomes after reconciliation" (60) | Final in 30; only the open row in 30 | final if visible, else `pending` |
| Cumulative, then "Signed review replacing the cumulative snapshot" (42) | Both in 21; only the cumulative in 21 | the review if visible, else the cumulative (`confirmed`, D15) |
| Signed seven-day reconciliations plus an "Operational dashboard export" (`case_164`, `case_323`) | dashboard is the latest row (27) | the signed value (23 and 13), never the dashboard |
| "Signed return reconciliation" (`case_161`: 90 to 83), "First verified publication ... migration pending" (`case_58`) | as stated | latest counted row |

Not qualifying outcomes: "Dashboard placeholder", "Session denominator", "Engaged sessions", "Paid outbound clicks" (funnel), and 34 "Planning deck labels..." rows. Secondary windows: 54 of 61 metrics have a single `window_days`; 7 mix windows.

### Comparisons, peers and priced tests

- **Pooled deliveries.** 10 (scope, ad) pairs have two deliveries, same date, spend split about 60/40, both in arm_02 of one A/B test (`case_412`, 638, 639, 107, 457, 449, 161, 565, 58, 355). Pool spend, outcomes, numerators and denominators; list the delivery IDs.
- **case_85 (PUMA).** Control ad_97 $5.68 per order, 63/665 = 9.47%. Edit ad_174 $3.24 per order, but its secondary is NULL/791 at `as_of` 10-17 (settles 10-22); the settled 70/791 = 8.85% is reported 10-24 and invisible (D17).
- **case_109.** Open row (04-04), final row 0 (04-06), placeholder 0 (04-07), `as_of` 04-07: the settled zero is `confirmed` value 0, so a follow-up test is recommended.
- **Language.** `case_388`, `455` (Hyderabad, audience `en-IN`): English against Telugu copy, so the audience setting differs from the copy. `case_638-643` (Nashik, `mr-IN`): English control against Marathi copy; arm_02 spans two deliveries. `case_642` (Stripe, English and Spanish): the Spanish audit has 100 cohort, 98 adjudicated, 0 misroutes, 2 unresolved; limit 2%; best 0/100 = 0%, worst 2/100 = 2.00% (passes, inclusive), tolerable additional misroutes 2.
- **Peers.** 14 peer ads in 45 peer scopes. `case_33` (the only sample with a peer) rejects the peer as a benchmark but borrows its free-delivery line as a creative idea. `case_46`: the reference delivery is the client's own, in an ineligible scope, reporting only paid outbound clicks (3 to 9 March), so it is not comparable on goal. `case_68`: New Balance outcome is a different goal; audience text matches; window 09-03 to 09-16.
- **Priced tests (14).** Test cost = 2 x per-arm + one-time fee, compared with the balance after rollout (`case_121`: 2 x 27 + 6 = 60). All ask about "any stated review date"; none states one.
- **A/B overview.** 98 comparisons, all two-arm; 96 are in scored cases and only 2 in samples (`ab-test_01`, `ab-test_32`). Changed element (rough counts): opening line or scene 48, other (image, attachment) 32, CTA 9, language 8, text-only 1. No `ab_tests` row is reported after `as_of`; leakage can still occur through the outcome and secondary rows each arm points to.

## 5. Traps

1. A post-cutoff snapshot makes an option look perfect (`case_01`, `case_12`, `case_03`).
2. The cheapest option can fail the secondary limit; apply the limit first.
3. Several caps apply at once: take the minimum (scope cap shared across ads, ad cap, budget).
4. Pending is not a pass (`meets_limit` null).
5. Dashboard, operational, provisional, placeholder and planning rows are not the qualifying count.
6. A settled zero is `confirmed` value 0; a placeholder zero is not.
7. Use `delivery_report`, not the planning-deck label.
8. Floats break projections (28.998 must floor to 28) and exact limits (95/100 against 95).
9. A language effect must not be credited to the copy alone when the audience setting differs.
10. Ineligible scopes (468) and peer scopes are never funded.

## 6. Glossary

| Term | Meaning |
| --- | --- |
| Case | One request row; one output row |
| Scope | A bookable placement slot with eligibility and a spend cap |
| Delivery | One ad in one scope on one date; reports hang off it |
| Primary metric | The `objective`: cost per outcome, net value, or most confirmed outcomes |
| Secondary limit | The metric to protect, with operator and limit |
| `as_of` | Evidence cutoff; later rows do not exist for the case |
| Pending | A report whose count is not settled (`count` NULL, `settles_on` set) |
| Arm | One side of an A/B comparison; can span several deliveries |
| Peer ad | An ad from a similar company; benchmark only when goal, audience and window match |
| Unallocated | Budget minus rollout allocations only; test costs are excluded |

The evaluation does not measure whether the model truly looked at the media, prose quality beyond the rubric, or distance from the best possible allocation. The hidden judge criteria are unknown; the 37 samples are the only worked evidence.
