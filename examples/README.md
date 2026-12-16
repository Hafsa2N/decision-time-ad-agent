# Example decisions

Four rows from the agent's `output.csv`, each chosen because the obvious answer is wrong. The full 500-row output is not published: it is built from the challenge's data and is a complete answer set for its scored cases.

| Case | Trap | What the agent did |
| --- | --- | --- |
| `case_323` | A newer unsigned dashboard count makes another ad look best | Used only the signed report and funded `ad_05` |
| `case_516` | Two ads look close on results, but the placement only accepts a creative showing a specific product | The vision check found only `ad_11` shows it, so only `ad_11` is funded |
| `case_642` | A routing audit still has unresolved checkouts, so the secondary rate is not settled | Worked out the worst case: even if every unresolved checkout fails, it meets the 2% limit, so the ad can be funded |
| `case_442` | Booking packages cannot be split, and each market has its own limit | Booked the package that meets the per-market limit and left $20 unspent rather than break a rule |

Each row has the allocation, the metrics behind it (recomputed independently by the evaluator), the evidence it cites, and a short rationale.
