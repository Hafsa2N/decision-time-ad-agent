# Token usage and cost

Final full run over 500 requests that produced `output.csv`. Figures are the usage each call reported.

| Provider | Model | New calls | Replayed from cache | Input tokens | Output tokens | API-equivalent cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| claude_code | claude-haiku-4-5-20251001 | 34 | 1 | 232,245 | 56,214 | $0.7007 |
| claude_code | claude-sonnet-5 | 29 | 32 | 200,078 | 43,864 | $1.2237 |

- Total calls: 96 (63 new, 33 replayed). Replayed calls are counted with the tokens they used when first made.
- Total tokens: 532,401 (432,323 input, 100,078 output). Input includes prompt-cache writes and reads.
- Average per request: 1,064.8 tokens.
- Estimated cost at API rates: $1.9244 in total, $0.003849 per request, as estimated by Claude Code.
- Amount billed: $0. Calls ran on a Claude subscription with paid extra usage turned off.
- Calls by step: check_creative_requirement 32, inspect_creative 25, interpret_terms 5, investigate 15, write_plans 19.
