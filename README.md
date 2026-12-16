# Decision-Time Evidence: a campaign budget agent

An agent that decides which ads a marketing agency should fund, where, and how much, using only the evidence that was valid when the decision was made. Built for **HackerRank Orchestrate, December 2026: "Are the Campaigns Working?"**

<p align="center">
  <img src="docs/images/result.png" alt="Finished #271 of 4,448 with a final score of 74.0 out of 100" width="760">
</p>
<p align="center">
  <img src="docs/images/bronze-medal.png" alt="HackerRank Orchestrate bronze medal" width="90"><br>
  <sub>Bronze medalist, HackerRank Orchestrate</sub>
</p>

## At a glance

- **Result:** #271 of 4,448 participants (top 6%), final score 74.0 / 100, bronze medal.
- **Idea:** a record is valid *for a claim, on a date*. Code rebuilds what was true at the decision date; the AI only does judgement.
- **Safety:** the AI never sets an amount. Every number and ID it writes is checked against the evidence, and unsupported text is dropped.
- **Checked by:** a separate evaluator that shares no code with the agent and recomputes every number. Its own tests corrupt the official answers to show it catches mistakes.
- **Cost:** $0 billed. It runs on a Claude subscription with paid usage off, and a replay reproduces the output byte for byte.
- **After the interview:** fixed the gap the interviewer found (where extracted numbers come from), and the improvements it exposed. Details below.

| Folder / file | What it does |
| --- | --- |
| `code/evidence.py` | Rebuilds the evidence that was valid at each request's decision date |
| `code/allocate.py` | Reads the request's hard rules and splits the budget under every cap |
| `code/claims.py` | Decides what a completed A/B test may claim, and what would change the plan |
| `code/creative.py` | Shows the AI the exact video window viewers saw, to check creative rules |
| `code/agent.py` | Runs the AI steps and verifies everything they return |
| `code/main.py` | Runs all 500 requests and writes `output.csv` |
| `code/evaluation/` | The independent evaluator and its reports |
| `code/tests/` | 66 offline tests, no AI calls needed |
| `examples/` | Four real decisions where the obvious answer is wrong, with the agent's output |

## The problem

500 client requests across 30 campaigns. Each gives a budget, a result to improve (cheapest fulfilled orders, most confirmed outcomes, or highest net value) and a limit on a second metric to protect, such as returns at or below 8%. The agent must pick ads and markets, split the budget, recommend creative edits or A/B tests when asked, leave money unspent when the evidence does not support spending it, and say what would change the plan. The evidence sits in SQLite tables (ads, deliveries, outcome reports, secondary reports, ad limits, A/B tests, video segments), campaign briefs, and image and video files.

The data is full of traps where the obvious number is wrong: revised and superseded reports, unsigned dashboard counts, records published after the decision date, caps announced early but effective later, pending results, contaminated experiments, and placements that only accept a specific product in the creative. The simple rule, "take the latest number and fund the cheapest ad that passes the limit", breaks a stated hard constraint in 19 scored cases and reaches a different allocation in 34.

## The idea

A record is not simply valid or invalid. **It is valid for a claim, on a date.** A report published after the cutoff did not exist yet. A cap effective tomorrow does not limit today. A signed report outranks a newer unsigned count. A completed A/B test can justify funding an ad without proving which edit caused the lift, so funding an ad and crediting its edit are separate decisions.

## How it works

| Step | File | Model? |
| --- | --- | --- |
| Rebuild what was true at the decision date: published, effective, signed, superseded, pending. Every record gets a disposition and a reason. | `evidence.py` | no |
| Parse hard rules in the request (minimum outcomes, shared caps, single blocks, contribution terms, bounded audits); split the budget under every cap and check the plan | `allocate.py` | no |
| Check the creative viewers actually saw (only the served clip window) against a creative rule | `creative.py` | Sonnet, vision |
| Read unusual test prices and booking packages; every number must be cited from the source | `agent.py` | Sonnet |
| State what each completed test may claim, and what would flip the plan | `claims.py` | no |
| Investigate ambiguous cases with tools; write creative advice and test proposals | `agent.py` | Haiku |
| Verify every ID and number in model text; drop what fails, piece by piece | `agent.py` | no |

```mermaid
flowchart LR
    R[Client request<br/>budget, goal, limit] --> E[Evidence engine<br/>what was true at the decision date]
    E --> A[Allocator<br/>every cap and rule]
    C[AI vision check<br/>served creative] --> A
    T[AI term reading<br/>every number cited] --> A
    A --> L[Claim licence<br/>and flip points]
    L --> W[AI advice<br/>tests and creative]
    W --> V{Verifier<br/>IDs and numbers}
    V -->|passes| O[output.csv]
    V -->|fails| F[dropped and logged]
    O --> X[Independent evaluator<br/>own SQL, recomputes all]
```

**Code owns facts, maths and money. The model owns judgement, and never sets an amount.**

The model runs through the official Claude Code CLI on a subscription, with paid extra usage turned off: **$0 billed**. Replies are cached by content hash, so `LLM_REPLAY=1` reproduces `output.csv` byte for byte.

## An evaluator that does not trust the agent

`code/evaluation/main.py` imports nothing from the agent. It selects evidence again with its own SQL, recomputes every metric, and checks citations, dates, eligibility, caps, budget, the secondary limit, comparisons and creative references. To show it is not a rubber stamp, `tests/test_evaluator.py` corrupts the official worked answers (overspends, wrong metrics, foreign citations, ineligible placements, broken JSON) and confirms each one is rejected.

## Results

| | Submitted | After the interview |
| --- | ---: | ---: |
| Evaluator PASS / REVIEW / FAIL (500 cases) | 485 / 14 / 1 | 487 / 13 / 0 |
| Allocations changed by the fixes | | 0 of 500 |
| Model-written rationales | 10 | 187 |
| Proposed tests / with a cost | 81 / 0 | 191 / 12 |
| Creative recommendations | 59 | 101 |
| Billed | $0 | $0 |

On the 37 official sample cases, allocations matched 37 of 37 and all 270 metric rows matched.

## What the interview found, and the fix

The interviewer walked one thread to its end: after the model extracts a number, every check tested what the number led to (is the field filled, does the plan fit the budget) and none tested where it came from. A price and a duration swapped between fields would both "appear in the text" and could still produce a feasible plan.

The fix is **span citation**. The model returns, for every number, the exact words it came from. Code checks that the words are in the source, the number is inside them, and it carries the right unit (`$`, days, `%`, or a plain count). A package buy must name its own ad in its quote. When terms span two sentences, the quote can be several snippets. Anything uncited or misattached is held, never guessed. The regression test is the interview's own example.

Fixing that exposed more silent failures, now fixed:

- A valid model test was dropped because the *code-written* rationale was over the word limit. Pieces are now verified on their own.
- The model wrote "Ad 147" in plain words, as asked, and the verifier read 147 as an unsupported number. This had wrongly rejected most model rationales.
- Writer batches that failed fell back to template text without any record. Every case now records a writer status, unreadable batches are retried in halves, quota stops are never retried, and a missing requested test or creative note is asked for once more.
- The evaluator could not read bounded audits ("2 of 100 still unresolved"); it now checks the worst case against the limit.

The commit history shows the submitted version (tag `submitted`) and the fixes separately.

## Known limits

- Rules in request text are found by wording patterns; unfamiliar wording gets a second reading only when it contains a rule-like cue.
- Creative verdicts have not been compared with human labels, and a confident wrong verdict is not escalated.
- Model text is checked for IDs, numbers and shape, not for whether a causal claim is licensed; completed-test findings are written by code for that reason.

## Run it

The dataset is not included. Get it from the [challenge repository](https://github.com/interviewstreet/hackerrank-orchestrate-december26) and place its `dataset/` folder next to `code/`.

```bash
pip install -r code/requirements.txt
claude auth login                     # Claude Code, signed in with a subscription
python code/main.py                   # writes output.csv and code/evaluation/usage_report.md
python code/evaluation/main.py        # writes code/evaluation/evaluation.md
python -m unittest discover -s code/tests -p "test_*.py"
```

No API key is needed or read by default. To use a billed API instead, set `LLM_PROVIDER`, `LLM_MODEL` and that provider's key; there is no silent fallback.

## How I built it

This was built for an AI-orchestration challenge, so working with AI agents was the task itself: it was graded on the agent transcript, the code, the output and a live interview. I set the direction and made the calls; AI coding agents wrote most of the code under those rules.

**My part**
- Chose the approach: a deterministic evidence engine for facts and money, with the model limited to judgement, instead of letting an LLM decide budgets.
- Set the rules the agents had to follow: never touch the dataset, never hardcode a case or use the sample answers, never fabricate usage or results, keep API spend at $0, and require an evaluator that shares no code with the agent.
- Required proof instead of claims: corruption tests for the evaluator, a regression test for every bug found, and replays that reproduce the output byte for byte.
- Ran a second agent (Codex) as an independent reviewer, which found the silent writer failures.
- Defended the design in the live interview, then fixed the gap it exposed.

**The AI's part**
- Claude Code (Claude Opus) wrote most of the implementation and tests under those rules. Codex reviewed it and proposed the writer-status and bounded-audit fixes.
- Inside the product, Claude Sonnet and Haiku check creatives, read terms and write advice. Every output is verified by code.

Nothing was kept on trust: every change had to pass a test or an independent check.
