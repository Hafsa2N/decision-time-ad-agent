"""Generate output.csv.

    python code/main.py                      full scored run
    python code/main.py --cases case_516     selected cases, written to runs/
    python code/main.py --input sample_marketing_requests.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from agent import Agent  # noqa: E402
from creative import Studio, served_window  # noqa: E402
from evidence import Store, build_packet  # noqa: E402
from llm import Model, ModelUnavailable  # noqa: E402

ASK_TEST = re.compile(r"propose|follow-up|\btest\b|experiment|A/B|what to test", re.I)
ASK_CREATIVE = re.compile(r"opening|framing|creative brief|new creative|\bedit\b|what to keep|headline|which (?:visual|shot|line|detail)", re.I)
ASK_TEST_PROPOSAL = re.compile(
    r"\b(?:propose|design|recommend|suggest|run|conduct)\b.{0,60}\b(?:A/B\s+)?(?:test|experiment|comparison)\b|"
    r"\b(?:test|experiment|comparison)\b.{0,60}\b(?:would show|would justify|should change|to test)\b|"
    r"\b(?:what|which)\s+(?:A/B\s+)?test\b|\bhow would you test\b|"
    r"\b(?:follow[- ]?up|next|clean)\s+(?:A/B\s+)?test\b|"
    r"\btest the second variant later\b|\bclean comparison if needed\b|\bwhere could we repeat it\b", re.I)
RULE_CUE = re.compile(r"shared (?:cap|limit)|combined (?:cap|limit)|indivisible|all-or-nothing|cannot be split|minimum of \w+ confirmed|approval requires", re.I)
COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def chunks(x, n):
    return [x[i:i + n] for i in range(0, len(x), n)]


def guarded(fn, label, log):
    """Run one model step. Quota or provider failure is recorded and the case falls back to code-only output."""
    def call(*args):
        try:
            fn(*args)
        except (ModelUnavailable, RuntimeError, KeyError, TypeError, AttributeError, ValueError) as e:
            log.append(f"{label}: {type(e).__name__}: {str(e)[:200]}")
    return call


def write_group(agent, group, drafts, log, feedback=None, split=True):
    """Write one batch. Every case gets an explicit status. A reply that cannot be read is retried once as two
    smaller batches; a quota or provider stop is never retried."""
    for state in group:
        state["writer_response_status"] = "request_failed"
    try:
        plans, _ = agent.write(group, feedback)
        drafts.update(plans)
    except ModelUnavailable as e:
        log.append(f"write: {type(e).__name__}: {str(e)[:200]}")
    except (RuntimeError, KeyError, TypeError, AttributeError, ValueError) as e:
        log.append(f"write: {type(e).__name__}: {str(e)[:200]}")
        if split and len(group) > 1:
            half = len(group) // 2
            for part in (group[:half], group[half:]):
                write_group(agent, part, drafts, log, feedback, split=False)


def missing_deliverables(s, plan):
    """What the client asked for that the writer's plan does not contain."""
    want, plan = s.get("expected_deliverables", {}), plan or {}
    gaps = []
    if want.get("test_proposal") and not plan.get("proposed_tests"):
        gaps.append("The client asked for a test proposal: give exactly one in proposed_tests.")
    if want.get("creative_recommendation") and not plan.get("creative_recommendations"):
        gaps.append("The client asked for creative advice: give exactly one creative_recommendation.")
    return gaps


def repair(agent, writers, drafts, log, batch):
    """One more request for cases whose plan left out a requested deliverable. A new plan replaces the old one
    only when it now contains everything that was asked for."""
    todo = [s for s in writers if s.get("writer_response_status") != "request_failed" and missing_deliverables(s, drafts.get(s["packet"]["case_id"]))]
    for group in chunks(todo, batch):
        before = {s["packet"]["case_id"]: s.get("writer_response_status") for s in group}
        feedback = {s["packet"]["case_id"]: missing_deliverables(s, drafts.get(s["packet"]["case_id"])) for s in group}
        fresh = {}
        write_group(agent, group, fresh, log, feedback, split=False)
        for s in group:
            cid = s["packet"]["case_id"]
            if cid in fresh and not missing_deliverables(s, fresh[cid]):
                drafts[cid] = fresh[cid]
                s["trace"].append({"step": "writer_repair", "asked_for": feedback[cid], "result": "accepted"})
            else:
                s["writer_response_status"] = before[cid]
                s["trace"].append({"step": "writer_repair", "asked_for": feedback[cid], "result": "still missing"})
    return len(todo)


def run(requests, store, model, workers=4, batch=8):
    agent, log = Agent(store, model, Studio(store, model)), []
    states = [agent.prepare(build_packet(store, q)) for q in requests]
    for s in states:
        q = s["packet"]["question"]
        s["asks"] = {"creative_advice": bool(ASK_CREATIVE.search(q)), "test_proposal": bool(ASK_TEST.search(q) or ASK_TEST_PROPOSAL.search(q))}
        # Keep legacy writer routing intact; use this narrower flag only to audit whether
        # a proposal was actually requested, not merely mentioned (for example test mode).
        s["expected_deliverables"] = {
            "creative_recommendation": s["asks"]["creative_advice"],
            "test_proposal": bool(ASK_TEST_PROPOSAL.search(q)),
        }
    with ThreadPoolExecutor(workers) as pool:
        # Rule-like wording that no pattern parsed gets a second reading with verbatim quotes.
        unread = [s for s in states if RULE_CUE.search(s["packet"]["question"]) and not (set(s["d"]) - {"quotes"})]
        list(pool.map(guarded(agent.cross_check, "cross_check", log), chunks(unread, 8)))
        groups = {}
        for s in states:
            if s["requirement"]:
                groups.setdefault(agent.gate_key(s), []).append(s)
        list(pool.map(lambda g: guarded(agent.check_creatives, "creative_gate", log)(*g), [(k, c) for k, v in groups.items() for c in chunks(v, 3)]))
        list(pool.map(guarded(agent.interpret, "terms", log), chunks([s for s in states if agent.needs_terms(s)], 6)))
        for s in states:
            if s["requirement"] and not s["verdicts"]:
                s["gates"], s["gate_unchecked"] = {c["ad_id"]: False for c in s["packet"]["options"]}, True
                s["trace"].append({"step": "check_creative_requirement", "requirement": s["requirement"], "verdicts": {}, "note": "not checked; ads held"})
            agent.decide(s)

        hard = [s for s in states if agent.needs_investigation(s)]
        for s in hard:
            s["trace"].append({"step": "escalate", "reasons": agent.needs_investigation(s)})
        writers = [s for s in states if any(s["asks"].values())]
        need, wanted = {}, {}
        for s in writers:
            p = s["packet"]
            windows = {o["ad_id"]: served_window(o) for o in p["options"]}
            ads = {a["ad_id"] for a in s["result"]["allocations"]} | {x["ad_id"] for x in agent.reference(p) if x["ad_source"] == "peer"}
            wanted[p["case_id"]] = {a: windows.get(a) for a in sorted(ads)}
            for a, w in wanted[p["case_id"]].items():
                if store.media(a):
                    need.setdefault(agent.studio.fingerprint(a, w), (a, w))
        list(pool.map(guarded(agent.studio.inspect_batch, "inspect", log), chunks([need[k] for k in sorted(need)], 4)))
        for s in writers:
            s["seen"] = {a: agent.studio.seen[agent.studio.fingerprint(a, w)] for a, w in wanted[s["packet"]["case_id"]].items()
                         if store.media(a) and agent.studio.fingerprint(a, w) in agent.studio.seen}
        list(pool.map(guarded(agent.investigate, "investigate", log), hard))

        drafts = {}

        list(pool.map(lambda group: write_group(agent, group, drafts, log), chunks(writers, batch)))
        print(f"writer cases sent back for a missing deliverable: {repair(agent, writers, drafts, log, batch)}")
    for s in states:
        plan = agent.assemble(s, drafts.get(s["packet"]["case_id"]), agent.facts(s))
        s["row"] = agent.output(s, plan)
    print(f"model steps that failed: {len(log)}", *log[:8], sep="\n  ")
    return states


def usage_report(usage, n, path):
    rows = [json.loads(x) for x in open(usage, encoding="utf-8")]
    by = {}
    for u in rows:
        name = ", ".join(u.get("models") or [u["model"]])
        b = by.setdefault((u["provider"], name), [0] * 6)
        b[0 if not u["cached"] else 1] += 1
        b[2] += (u["input"] or 0) + u.get("cache_write", 0) + u.get("cache_read", 0)
        b[3] += u["output"] or 0
        b[4] += u.get("api_equivalent_usd") or 0
    tot = [sum(v[i] for v in by.values()) for i in range(6)]
    table = ["| Provider | Model | New calls | Replayed from cache | Input tokens | Output tokens | API-equivalent cost |", "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    table += [f"| {p} | {m} | {b[0]} | {b[1]} | {b[2]:,} | {b[3]:,} | ${b[4]:.4f} |" for (p, m), b in sorted(by.items())]
    steps = {}
    for u in rows:
        steps[u["purpose"]] = steps.get(u["purpose"], 0) + 1
    text = ["# Token usage and cost", "", f"Final full run over {n} requests that produced `output.csv`. Figures are the usage each call reported.", ""] + table + [
        "", f"- Total calls: {tot[0] + tot[1]} ({tot[0]} new, {tot[1]} replayed). Replayed calls are counted with the tokens they used when first made.",
        f"- Total tokens: {tot[2] + tot[3]:,} ({tot[2]:,} input, {tot[3]:,} output). Input includes prompt-cache writes and reads.",
        f"- Average per request: {(tot[2] + tot[3]) / n:,.1f} tokens.",
        f"- Estimated cost at API rates: ${tot[4]:.4f} in total, ${tot[4] / n:.6f} per request, as estimated by Claude Code.",
        "- Amount billed: $0. Calls ran on a Claude subscription with paid extra usage turned off.",
        "- Calls by step: " + ", ".join(f"{k} {v}" for k, v in sorted(steps.items())) + ".", ""]
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=os.path.join(ROOT, "dataset"))
    ap.add_argument("--input", default="marketing_requests.csv")
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    full = a.input == "marketing_requests.csv" and not a.cases
    out_dir = os.path.join(HERE, "traces") if full else os.path.join(HERE, "runs")
    os.makedirs(out_dir, exist_ok=True)
    usage = os.path.join(out_dir, "usage.jsonl")
    open(usage, "w").close()
    try:
        model = Model(os.path.join(HERE, ".cache"), usage)
    except ModelUnavailable as e:
        sys.exit(f"Cannot run: {e}")
    store = Store(a.dataset)
    requests = [q for q in store.requests(a.input) if not a.cases or q["case_id"] in a.cases]
    states = run(requests, store, model, a.workers)
    path = os.path.join(ROOT, "output.csv") if full else os.path.join(out_dir, "output.csv")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(s["row"] for s in states)
    with open(os.path.join(out_dir, "agent_traces.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        for s in states:
            fh.write(json.dumps({"case_id": s["packet"]["case_id"], "as_of": s["packet"]["as_of"], "trace": s["trace"]}, ensure_ascii=False) + "\n")
    if full:
        usage_report(usage, len(states), os.path.join(HERE, "evaluation", "usage_report.md"))
    print(f"{len(states)} plans -> {path}")


if __name__ == "__main__":
    main()
