# Campaign budget agent

Decides which ads to fund, where and how much, from the evidence that was valid on each request's `as_of` date.

## Run

```bash
pip install -r code/requirements.txt
claude auth login                     # Claude Code, signed in with your own subscription
python code/main.py                   # writes output.csv and evaluation/usage_report.md
python code/evaluation/main.py        # writes evaluation/evaluation.md
python code/tests/test_engine.py && python code/tests/test_evaluator.py
```

Unpack this archive into a folder named `code/` and place the kickoff `dataset/` folder beside it. No API key is needed or read by default.
Settings: `LLM_MODEL` (vision, default `sonnet`), `LLM_TEXT_MODEL` (default `haiku`), `CLAUDE_BIN`, `LLM_EFFORT`.
To use a billed API instead, set `LLM_PROVIDER` (anthropic, openai, gemini, openrouter, xai), `LLM_MODEL` and that provider's key variable. There is no silent fallback.

## How it works

A record is not simply valid or invalid. It is valid for a claim, on a date. Each step keeps that distinction.

| Step | File | Model? |
| --- | --- | --- |
| Rebuild the state at `as_of`: published, effective, signed, superseded, pending | `evidence.py` | no |
| Read limits stated in the request; split budget under every cap | `allocate.py` | no |
| Check the served creative against a creative rule, using the exact clip window viewers saw | `creative.py` | Sonnet, vision |
| Read unusual test prices and booking packages; numbers must appear in the source | `agent.py` | Sonnet, because it affects money |
| Second reading of rule-like wording that no pattern recognised; needs a verbatim quote | `agent.py` | Haiku, only when triggered |
| Tool loop (brief, performance, limits, tests, creative, plan) for ambiguous cases | `agent.py` | Haiku, only when triggered |
| State what a completed test can and cannot prove, and what would flip the plan | `claims.py` | no |
| Creative advice and test proposals, when the request asks | `agent.py` | Haiku |
| Verify every number and ID in model text; drop what fails | `agent.py` | no |

The model never sets an amount. If it fails or the plan quota runs out, the case still gets a code-written plan, and an ad whose creative rule could not be checked is held rather than funded.

## How comparisons are used

Code pools the deliveries in each arm and reports spend, outcomes and the secondary result. It then decides what the test may claim: credit for one element only when one thing changed, the whole ad when several did, and nothing when the groups were contaminated or unsettled. Funding an ad and crediting its edit are separate decisions.

## How the evaluator reviews decisions

`evaluation/main.py` imports nothing from the agent. It selects evidence again with its own SQL, recomputes every metric, and checks citations, dates, eligibility, caps, budget, the secondary limit, comparisons and creative references. `tests/test_evaluator.py` corrupts the official worked plans and confirms each corruption is rejected.

## Cost and repeatability

Allocations, metrics, limits and test findings are deterministic once the creative verdicts are known. Creative verdicts and model-written text can vary between runs. Replies are cached locally by content hash, including the image bytes, so a repeat run on the same machine makes no new calls; `LLM_REPLAY=1` enforces that. Actual usage is in `evaluation/usage_report.md`.

## Known limits

- Rules in request text are found by wording patterns. Unfamiliar wording gets a second reading only when it contains a rule-like cue.
- Creative verdicts were not compared with human labels.
