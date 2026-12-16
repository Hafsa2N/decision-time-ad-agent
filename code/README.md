# Campaign budget agent

Decides which ads to fund, where and how much, from the evidence that was valid on each request's `as_of` date.

## Run

```bash
pip install -r code/requirements.txt
claude auth login                     # Claude Code, signed in with your own subscription
python code/main.py                   # writes output.csv and evaluation/usage_report.md
python code/evaluation/main.py        # writes evaluation/evaluation.md
python -m unittest discover -s code/tests -p "test_*.py"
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

## After the interview

The submitted version is tagged `submitted`. The interview found one real gap: every check after term reading tested what a number led to (is the field present, does the plan fit the budget), never where it came from. A number attached to the wrong field could pass if the plan still looked feasible. Fixes since then:

| Gap | Fix | Test |
| --- | --- | --- |
| A number could be attached to the wrong field | Every extracted number needs an exact quote from the source containing it with the right unit ($, days, %, plain count). Each package buy must name its own ad. Quotes may be several snippets when the terms span sentences. Anything uncited or misattached is held, never guessed. | `test_swapped_numbers_are_caught`, `test_package_buy_must_cite_its_own_ad` |
| A valid test was dropped because the code-written rationale was over the word limit | Each model piece is verified on its own | `test_interview_fixes`, `test_quality_fixes` |
| "Ad 147" in plain words read as an unsupported number, so most model rationales were rejected | Plain-word ad names map to evidence IDs before checking, only for ads in the case | `test_plain_word_ad_names_become_evidence_ids` |
| Failed writer batches fell back silently | Every case records a writer status; an unreadable batch is retried as halves; a quota stop is never retried; a missing requested test or creative note is asked for once more | `Writer` tests |
| The evaluator could not read bounded audits (`case_642` FAIL) | It rebuilds the best and worst case from the request and checks the conservative edge | `test_quality_fixes` |

| | Submitted | Now |
| --- | ---: | ---: |
| Evaluator PASS / REVIEW / FAIL | 485 / 14 / 1 | 487 / 13 / 0 (stricter checks) |
| Allocations changed | | 0 of 500 |
| Model-written rationales | 10 | 187 |
| Proposed tests / with a cost | 81 / 0 | 191 / 12 |
| Creative recommendations | 59 | 101 |
| Billed | $0 | $0 |

## Known limits

- Rules in request text are found by wording patterns. Unfamiliar wording gets a second reading only when it contains a rule-like cue.
- Creative verdicts were not compared with human labels; a confident wrong verdict is not escalated.
- When the model returns a term without a quote, the term is held, so 3 priced tests still have no cost.
- Model text is checked for IDs, numbers and shape, not for whether a causal claim is licensed; completed-test findings are written by code for that reason.
