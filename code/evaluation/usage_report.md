# Token usage and cost

Final full run over 500 requests that produced `output.csv`. Figures are the usage each call reported.

| Provider | Model | New calls | Replayed from cache | Input tokens | Output tokens | API-equivalent cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| claude_code | claude-haiku-4-5-20251001 | 0 | 42 | 327,325 | 77,733 | $1.0207 |
| claude_code | claude-sonnet-5 | 0 | 60 | 197,295 | 45,461 | $1.2286 |

- Total calls: 102 (0 new, 102 replayed). Replayed calls are counted with the tokens they used when first made.
- Total tokens: 647,814 (524,620 input, 123,194 output). Input includes prompt-cache writes and reads.
- Average per request: 1,295.6 tokens.
- Estimated cost at API rates: $2.2493 in total, $0.004499 per request, as estimated by Claude Code.
- Amount billed: $0. Calls ran on a Claude subscription with paid extra usage turned off.
- Calls by step: check_creative_requirement 32, inspect_creative 24, interpret_terms 5, investigate 12, write_plans 29.
