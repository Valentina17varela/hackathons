# Token Usage and Cost Report

Run: the full-dataset run that produced the submitted `output.csv`
(500 scored requests, `dataset/marketing_requests.csv`), executed with
`python code/main.py --requests dataset/marketing_requests.csv --out output.csv`.

## Model usage

**This run made zero model calls.** The agent is fully deterministic:
every number in `output.csv` comes from exact `Fraction`/`Decimal`
arithmetic over the SQLite dataset, and every judgment call (snapshot
selection, ranking, caps, fallback families) comes from deterministic
rules and regexes. There is no network access, no API key, and no
model provider involved. The two-path extraction of D10/FR-18
(question-text inputs such as the D19 shared cap) is currently two
independent deterministic regex paths, not a parser-plus-model pair;
when the two paths disagree the case keeps its fallback row.

No model was chosen or billed, so the provisional model decision (D34)
has not been exercised: no provider, no model name, no temperature, no
cache, and no recorded responses exist for this run.

## Totals for the scored run

| Quantity | Value |
| --- | --- |
| Requests in the run | 500 |
| Model calls | 0 |
| Input tokens | 0 |
| Output tokens | 0 |
| Total tokens | 0 |
| Average tokens per request | 0 |
| Estimated total cost | $0 |
| Estimated cost per request | $0 |

Per-model breakdown: not applicable — zero models were used.

## Pipeline-updatable usage table

The table below is the single place the pipeline updates when a run
starts making model calls (the `agent/llm.py` ledger writes here via
`agent/usage.py`). Until then it stays exactly as follows:

```text
model calls: 0, input tokens: 0, output tokens: 0, estimated cost: $0
```

## What a model could add later

The pipeline is deliberately deterministic where a number decides
money. A model (provisional choice per D34, temperature 0) could later
add, without touching any allocation arithmetic:

- **Creative recommendations via vision** (D3): reading extracted video
  frames and images to justify keep/edit/make recommendations, citing
  exact timestamps, image details or lines of copy; today those cells
  are empty arrays in the analyzed rows.
- **A second extraction path** for numbers stated in question text
  (D10/FR-18): a model cross-check of the deterministic parser, with
  disagreements flagged and routed to the fallback row, as the two-path
  rule already specifies.
- **Comparison findings and rationale wording** (text only): narrative
  explanations of analyzed A/B comparisons and rationales, with every
  number still produced by the deterministic metrics.

Any such call would add tokens and cost to the table above; the
deterministic allocation, eligibility and limit checks would remain
model-free, so `output.csv` stays reproducible offline.
