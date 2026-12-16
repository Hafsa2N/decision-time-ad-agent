"""Independent evaluator for output.csv.

    python code/evaluation/main.py                         judge output.csv, write evaluation.md
    python code/evaluation/main.py --output X --input Y    judge another run, print only

It deliberately imports nothing from the agent. Evidence is re-selected from the raw tables with
SQL, and the plan is re-judged from the submitted CSV, so an engine bug is not repeated here.
Verdicts: PASS, REVIEW (valid plan, wording or explanation needs a look), FAIL (a rule is broken).
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
UNTRUSTED = ["%dashboard%", "%planning%", "provisional%", "%reconciliation pending%", "%still open%",
             "%partial export%", "%final day is incomplete%", "%first six hours%"]


class Raw:
    """All kickoff tables attached to one read-only connection."""

    def __init__(self, dataset):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        for t in ("ads", "case_scopes", "delivery_report", "outcome_reports", "secondary_reports", "ad_limits", "ab_tests", "video_segment_metrics"):
            src = sqlite3.connect("file:" + os.path.abspath(os.path.join(dataset, t + ".sqlite")).replace("\\", "/") + "?mode=ro", uri=True)
            rows = src.execute(f'SELECT * FROM "{t}"')
            cols = [c[0] for c in rows.description]
            self.db.execute(f'CREATE TABLE "{t}" ({",".join(chr(34) + c + chr(34) for c in cols)})')
            self.db.executemany(f'INSERT INTO "{t}" VALUES ({",".join("?" * len(cols))})', rows.fetchall())
            src.close()
        for t, c in (("delivery_report", "scope_id"), ("outcome_reports", "delivery_id"), ("secondary_reports", "delivery_id"), ("case_scopes", "case_id"), ("ab_tests", "delivery_id")):
            self.db.execute(f"CREATE INDEX i_{t} ON {t}({c})")
        self.dates = {}
        for t, k in (("outcome_reports", "report_id"), ("secondary_reports", "report_id"), ("ad_limits", "limit_id"), ("ab_tests", "comparison_id"), ("video_segment_metrics", "segment_report_id")):
            for r in self.q(f"SELECT {k} id, MAX(reported_on) d FROM {t} GROUP BY {k}"):
                self.dates[r["id"]] = r["d"]
        self.known = set(self.dates)
        for t, k in (("ads", "ad_id"), ("case_scopes", "scope_id"), ("delivery_report", "delivery_id")):
            self.known |= {r[0] for r in self.q(f"SELECT {k} FROM {t}")}

    def q(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def outcome(self, delivery, event, as_of):
        """Latest trusted count. A newer open row means the result is pending again."""
        weak = " OR ".join(["lower(coalesce(measurement_definition,'')) LIKE ?"] * len(UNTRUSTED))
        r = self.q(f"""SELECT count FROM outcome_reports WHERE delivery_id=? AND event=? AND stage='outcome' AND reported_on<=?
                       AND (count IS NULL OR NOT ({weak})) ORDER BY reported_on DESC, count IS NULL LIMIT 1""", delivery, event, as_of, *UNTRUSTED)
        return r[0]["count"] if r else None

    def secondary(self, delivery, metric, as_of):
        r = self.q("SELECT numerator n, denominator d FROM secondary_reports WHERE delivery_id=? AND metric=? AND reported_on<=? ORDER BY reported_on DESC, numerator IS NULL LIMIT 1",
                   delivery, metric, as_of)
        return (r[0]["n"], r[0]["d"]) if r and r[0]["n"] is not None and r[0]["d"] else (None, None)

    def limit(self, scope, ad, as_of):
        rows = self.q("SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND reported_on<=? AND effective_on<=? ORDER BY effective_on DESC, reported_on DESC", scope, ad, as_of, as_of)
        late = re.compile(r"^\s*(next|preliminary|provisional|earlier provisional|the unsigned)|not approved for the current|too late to use|superseded by the signed", re.I)
        good = [r for r in rows if not late.search(r["reason"] or "")]
        return (good or rows or [None])[0]

    def pooled(self, scope, ad, req):
        """Every delivery of one ad in one placement, combined."""
        spend, n, num, den = 0.0, 0, 0, 0
        ok_n = ok_s = True
        for d in self.q("SELECT delivery_id, spend_usd FROM delivery_report WHERE scope_id=? AND ad_id=?", scope, ad):
            spend += d["spend_usd"]
            c = self.outcome(d["delivery_id"], req["success_event"], req["as_of"])
            a, b = self.secondary(d["delivery_id"], req["secondary_metric"], req["as_of"])
            ok_n, ok_s = ok_n and c is not None, ok_s and a is not None
            n, num, den = n + (c or 0), num + (a or 0), den + (b or 0)
        rate = 100.0 * num / den if ok_s and den else None
        lim = float(req["secondary_limit_pct"])
        meets = None if rate is None else (rate <= lim + 1e-9 if req["secondary_operator"] == "<=" else rate >= lim - 1e-9)
        return {"spend": spend, "n": n if ok_n else None, "rate": rate, "meets": meets}


def nums(text):
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", text) if x.strip(",")]


def bounded_audit_bounds(req):
    """Independently reconstruct explicit fixed-cohort bounds stated in a request."""
    q = req["question"]
    cohort = re.search(r"fixed (\d+)-[\w-]+ cohort: (\d+) have been adjudicated and (\w+) are unresolved", q, re.I)
    audit = re.search(r"records (\d+) [\w-]+ among the (\d+) adjudicated", q, re.I)
    if not cohort or not audit:
        return None
    word_counts = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                   "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    unresolved_text = cohort.group(3).lower()
    unresolved = int(unresolved_text) if unresolved_text.isdigit() else word_counts.get(unresolved_text)
    total, adjudicated = int(cohort.group(1)), int(cohort.group(2))
    recorded, audit_adjudicated = int(audit.group(1)), int(audit.group(2))
    if (total <= 0 or unresolved is None or adjudicated < 0 or recorded < 0 or recorded > adjudicated
            or adjudicated + unresolved != total or audit_adjudicated != adjudicated):
        return None
    if not re.search(r"each unresolved [\w-]+ can add at most one [\w-]+", q, re.I):
        return None
    if not re.search(rf"denominator stays {total}(?:\D|$)", q, re.I):
        return None
    return {"best_case": 100.0 * recorded / total,
            "worst_case": 100.0 * (recorded + unresolved) / total}


def valid_reported_bounds(value):
    """Check shape and range before doing numeric comparisons; malformed JSON is a verdict, not a crash."""
    if not isinstance(value, dict) or set(value) != {"best_case", "worst_case"}:
        return None
    best, worst = value["best_case"], value["worst_case"]
    if (isinstance(best, bool) or isinstance(worst, bool)
            or not isinstance(best, (int, float)) or not isinstance(worst, (int, float))):
        return None
    if not (0 <= best <= worst <= 100):
        return None
    return float(best), float(worst)


def conservative_bound_meets(bounds, operator, limit):
    """Return the decision established by the conservative edge, or None if bounds are invalid."""
    checked = valid_reported_bounds(bounds)
    if checked is None:
        return None
    best, worst = checked
    if operator == "<=":
        return worst <= limit + 1e-9
    if operator == ">=":
        return best >= limit - 1e-9
    return None


def unit_value(req, raw, scope, ad):
    """Dollar value of one outcome: signed finance note, then signed terms in the request, then the request column. Less any incentive."""
    value = float(req["outcome_value_usd"]) if req.get("outcome_value_usd") else None
    dated = []
    for m in re.finditer(r"contribution terms published and effective on (\d{4}-\d\d-\d\d) are ([^;]*?)\. ", req["question"]):
        hit = re.search(r"\$([\d.]+)[^$]*? for " + ad + r"\b", m.group(2))
        if hit and m.group(1) <= req["as_of"]:
            dated.append((m.group(1), float(hit.group(1))))
    if dated:
        value = max(dated)[1]
    else:
        lim = raw.limit(scope, ad, req["as_of"])
        note = re.search(r"Contribution is \$(\d+(?:\.\d+)?) per qualifying", (lim["reason"] or "") if lim else "")
        if note:
            value = float(note.group(1))
    return None if value is None else value - float(req.get("incentive_cost_usd") or 0)


def judge(req, row, raw, trace):
    fail, review, steps = [], [], []
    cid, q, as_of = req["case_id"], req["question"], req["as_of"]
    try:
        A, M, C, X, E = (json.loads(row[k]) for k in HEADER if k.endswith("_json"))
    except ValueError as e:
        return "FAIL", [f"a JSON cell does not parse: {e}"], []
    for name in HEADER:
        if name.endswith("_json"):
            v = json.loads(row[name])
            if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
                fail.append(f"{name} is not an array of objects")
            if "\n" in row[name]:
                fail.append(f"{name} spans several lines")
    if fail:
        return "FAIL", fail, []

    # 1. Evidence
    scopes = {s["scope_id"]: s for s in raw.q("SELECT * FROM case_scopes WHERE case_id=?", cid)}
    own = {cid, req["campaign_id"]} | set(scopes)
    marks = ",".join("?" * len(scopes))
    for d in raw.q(f"SELECT delivery_id, ad_id FROM delivery_report WHERE scope_id IN ({marks})", *scopes):
        own |= {d["delivery_id"], d["ad_id"]}
    own_d = [x for x in own if x.startswith("delivery")]
    marks_d = ",".join("?" * len(own_d))
    for t, k in (("outcome_reports", "report_id"), ("secondary_reports", "report_id"), ("ab_tests", "comparison_id"), ("video_segment_metrics", "segment_report_id")):
        own |= {r[0] for r in raw.q(f"SELECT {k} FROM {t} WHERE delivery_id IN ({marks_d})", *own_d)}
    own |= {r[0] for r in raw.q(f"SELECT limit_id FROM ad_limits WHERE scope_id IN ({marks})", *scopes)}
    peers = raw.q("SELECT ad_id FROM ads WHERE campaign_id=? AND ad_source='peer'", req["campaign_id"])
    for r in peers:  # peer ads attached to this client campaign may be cited as ideas or references
        own.add(r["ad_id"])
        own |= {d[0] for d in raw.q("SELECT delivery_id FROM delivery_report WHERE ad_id=?", r["ad_id"])}
    for did in re.findall(r"delivery_\d+", q):
        own.add(did)
        own |= {r[0] for r in raw.q("SELECT ad_id FROM delivery_report WHERE delivery_id=?", did)}
        own |= {r[0] for r in raw.q("SELECT report_id FROM outcome_reports WHERE delivery_id=?", did)}
    cited = [e.get("source_id") for e in E]
    foreign = sorted({str(s) for s in cited if s not in own})
    if foreign:
        fail.append(f"cites records from outside this request: {', '.join(foreign[:4])}")
    late = sorted({s for s in cited if raw.dates.get(s, "") > as_of})
    if late:
        fail.append(f"cites records published after {as_of}: {', '.join(late[:4])}")
    steps.append(f"{len(cited)} sources checked")

    # 2. Numbers, recomputed from raw rows
    wrong = 0
    bounded_decisions = {}
    for m in M:
        sc, ad = m["scope"]["scope_id"], m["ad_variant_id"]
        p = raw.pooled(sc, ad, req)
        prim, sec = m["primary"], m["secondary"]
        if prim["name"] == "cost_per_outcome":
            want = p["spend"] / p["n"] if p["n"] else None
        elif prim["name"] == "max_confirmed_outcomes":
            want = p["n"]
        else:
            value = unit_value(req, raw, sc, ad)
            want = None if p["n"] is None or value is None else p["n"] * value - p["spend"]
        for got, exp in ((prim["value"], want),):
            if (got is None) != (exp is None) or (got is not None and abs(got - exp) > 0.011):
                wrong += 1
        bounds = sec.get("bounds_pct")
        if bounds is not None:
            expected_bounds = bounded_audit_bounds(req)
            checked_bounds = valid_reported_bounds(bounds)
            if (expected_bounds is None or p["rate"] is not None or sec.get("value") is not None or sec.get("status") != "pending"
                    or checked_bounds is None
                    or abs(checked_bounds[0] - expected_bounds["best_case"]) > 0.011
                    or abs(checked_bounds[1] - expected_bounds["worst_case"]) > 0.011):
                wrong += 1
            else:
                expected_meets = conservative_bound_meets(bounds, req["secondary_operator"],
                                                          float(req["secondary_limit_pct"]))
                if sec.get("meets_limit") is not expected_meets:
                    wrong += 1
                else:
                    bounded_decisions[(ad, sc)] = expected_meets
        else:
            if (sec["value"] is None) != (p["rate"] is None) or (sec["value"] is not None and abs(sec["value"] - p["rate"]) > 0.011):
                wrong += 1
            if sec["meets_limit"] is not p["meets"]:
                wrong += 1
    if wrong:
        fail.append(f"{wrong} metric values differ from the raw tables")
    steps.append(f"{len(M)} metric rows recomputed")

    # 3. Decision
    budget, total = float(req["budget_usd"]), 0.0
    funded = {}
    for a in A:
        sc, ad, usd = a["scope"]["scope_id"], a["ad_variant_id"], float(a["allocation_usd"])
        total += usd
        funded[(ad, sc)] = usd
        s = scopes.get(sc)
        if s is None or not s["eligible"]:
            fail.append(f"{ad} is funded in {sc}, which is not eligible")
            continue
        if not raw.q("SELECT 1 FROM delivery_report WHERE scope_id=? AND ad_id=?", sc, ad):
            fail.append(f"{ad} never ran in {sc}")
            continue
        p, lim = raw.pooled(sc, ad, req), raw.limit(sc, ad, as_of)
        if s["max_spend_usd"] is not None and sum(v for (x, y), v in funded.items() if y == sc) > s["max_spend_usd"] + 0.005:
            fail.append(f"{sc} goes over its ${s['max_spend_usd']:g} cap")
        if lim and lim["max_spend_usd"] is not None and usd > lim["max_spend_usd"] + 0.005:
            fail.append(f"{ad} goes over its ${lim['max_spend_usd']:g} cap ({lim['limit_id']})")
        if lim and lim["remaining_capacity"] is not None and p["n"] and usd / (p["spend"] / p["n"]) > lim["remaining_capacity"] + 0.01:
            fail.append(f"{ad} would exceed {lim['remaining_capacity']} remaining units")
        if not p["n"]:
            fail.append(f"{ad} is funded without a confirmed qualifying outcome")
        if p["meets"] is not True and bounded_decisions.get((ad, sc)) is not True:
            fail.append(f"{ad} is funded but its secondary result is {'not settled' if p['meets'] is None else 'over the limit'}")
    if abs(total + float(row["unallocated_budget_usd"]) - budget) > 0.005:
        fail.append(f"allocations plus unallocated do not equal ${budget:g}")
    if re.search(r"shared cap covers", q):
        m = re.search(r"shared cap covers (.*?) together", q)
        cap = re.search(r"\$([\d.]+)[^.]*shared cap|shared cap[^$]*\$([\d.]+)", q)
        if m and cap:
            names = set(re.findall(r"ad_\d+", m.group(1)))
            if sum(v for (a, _), v in funded.items() if a in names) > float((cap.group(1) or cap.group(2)).rstrip(".")) + 0.005:
                fail.append("the shared cap is exceeded")
    if re.search(r"single (?:indivisible )?block|one (?:indivisible )?block|cannot be split|indivisible", q) and len(A) > 1:
        fail.append("an all-or-nothing booking was split")
    gate = next((t for t in trace if t.get("step") == "check_creative_requirement"), None)
    blocked = {a for a, v in (gate or {}).get("verdicts", {}).items() if not v["meets"]}
    if blocked & {a for a, _ in funded}:
        fail.append("a funded ad fails today's creative rule")

    # Counterfactual: is a cheaper usable option left with room, and is that explained?
    if req["objective"] == "cost_per_outcome" and total:
        dearest = max(raw.pooled(sc, ad, req)["spend"] / max(raw.pooled(sc, ad, req)["n"] or 1, 1) for ad, sc in funded)
        for sc, s in scopes.items():
            if not s["eligible"] or s["max_spend_usd"] == 0:
                continue
            for r in raw.q("SELECT DISTINCT ad_id FROM delivery_report WHERE scope_id=?", sc):
                ad, p = r["ad_id"], raw.pooled(sc, r["ad_id"], req)
                lim = raw.limit(sc, ad, as_of)
                if (ad, sc) in funded or ad in blocked or not p["n"] or p["meets"] is not True or (lim and lim["max_spend_usd"] == 0):
                    continue
                room = s["max_spend_usd"] is None or sum(v for (x, y), v in funded.items() if y == sc) < s["max_spend_usd"] - 0.005
                if p["spend"] / p["n"] < dearest - 0.005 and room and ad not in row["rationale"]:
                    review.append(f"{ad} is cheaper and passes the limit, but the rationale does not say why it lost")
    if not A and float(row["unallocated_budget_usd"]) and not re.search(r"pending|limit|cap|eligib|settle|no |not |zero", row["rationale"], re.I):
        review.append("nothing is funded and the reason is unclear")
    steps.append("eligibility, caps, budget and limit rechecked")

    # 4. Comparisons
    tests = collections.defaultdict(dict)
    for r in raw.q(f"SELECT comparison_id, arm_id, delivery_id FROM ab_tests WHERE reported_on<=? AND delivery_id IN ({marks_d})", as_of, *own_d):
        tests[r["comparison_id"]].setdefault(r["arm_id"], []).append(r["delivery_id"])
    done = {c.get("comparison_id"): c for c in X if c.get("status") == "analyzed"}
    for t, arms in tests.items():
        if t not in done:
            review.append(f"completed test {t} is not analyzed")
        elif set(done[t].get("arms") or []) != set(arms):
            fail.append(f"{t} names the wrong arms")
    for c in X:
        if not all(isinstance(c.get(k), list) for k in ("arms", "varied", "held_fixed")):
            fail.append("a comparison is missing its arms, varied or held_fixed lists")
        if c.get("status") == "analyzed" and c.get("comparison_id") not in tests:
            fail.append(f"{c.get('comparison_id')} is not a completed test for this request")
        if c.get("status") == "proposed":
            rule = str(c.get("decision_rule") or "")
            if len(c.get("varied") or []) != 1:
                review.append("a proposed test changes more than one thing")
            if f"{float(req['secondary_limit_pct']):g}" not in rule:
                review.append("a proposed test's decision rule omits the secondary limit")
            if "estimated_cost_usd" in c and c.get("fits_budget") is not (c["estimated_cost_usd"] <= float(row["unallocated_budget_usd"]) + 0.005):
                fail.append("the test's fits_budget flag does not match its cost")
    if re.search(r"one-time .{0,20}fee|media per arm|per arm plus", q) and not any("estimated_cost_usd" in c for c in X):
        review.append("the request prices a test, but no cost is reported")
    steps.append(f"{len(tests)} completed tests checked")

    # 5. Creative references
    for c in C:
        ad, ref = c.get("ad_variant_id"), str(c.get("reference") or "")
        if not c.get("element") or not c.get("proposed_change"):
            fail.append("a creative recommendation lacks an element or change")
        if ad is None:
            continue
        if ad not in own:
            fail.append(f"a creative recommendation uses {ad}, which is not in this request")
            continue
        info = raw.q("SELECT ad_copy, cta, media_path FROM ads WHERE ad_id=?", ad)[0]
        if re.search(r"\d\d:\d\d", ref) and not re.search(r"\.(mp4|mov|webm)", info["media_path"] or "", re.I) and not c.get("source_id"):
            review.append(f"{ad} has no video, but a timestamp is cited")
        texts = " ".join(str(r[0]) + " " + str(r[1] or "") for r in raw.q(f"SELECT ad_copy, cta FROM ads WHERE ad_id IN ({','.join('?' * len([x for x in own if x.startswith('ad_')]))})", *[x for x in own if x.startswith("ad_")]))
        norm = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
        seen = norm(texts + " " + json.dumps(trace, ensure_ascii=False))
        for quote in re.findall(r"[“\"]([^”\"]{12,})[”\"]", ref):
            if norm(quote) not in seen:
                review.append(f"quoted text for {ad} was not found in its copy or inspection")
    if C or any(c.get("status") == "proposed" for c in X):
        steps.append(f"{len(C)} creative references checked")

    # 6. Rationale
    why = row["rationale"]
    if not why.strip():
        fail.append("rationale is empty")
    elif len(why.split()) > 130:
        review.append("rationale is long")
    if trace:
        if any(t.get("step") == "check_creative_requirement" and not t.get("verdicts") for t in trace):
            review.append("the creative rule was not checked, so the ads were held")
        writer = next((t for t in trace if t.get("step") == "write_and_verify"), None)
        if writer:
            status = writer.get("response_status")
            if status not in ("complete", "not_requested"):
                review.append(f"writer response is {status or 'unrecorded'}; requested deliverables may be incomplete")
            expected = writer.get("expected_deliverables") or {}
            if expected.get("creative_recommendation") and not C:
                review.append("requested creative recommendation is missing from the assembled output")
            if expected.get("test_proposal") and not any(c.get("status") == "proposed" for c in X):
                review.append("requested test proposal is missing from the assembled output")
            if writer.get("unexpected_case_ids") or writer.get("invalid_entry_count"):
                review.append("writer response included unexpected case IDs or malformed entries")
            if any(d.get("piece") in ("creative", "proposed test") for d in writer.get("dropped", [])):
                review.append("requested creative or test advice was dropped during validation")
    else:
        review.append("no agent trace for this case")
    return ("FAIL" if fail else "REVIEW" if review else "PASS"), list(dict.fromkeys(fail + review)), steps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=os.path.join(ROOT, "dataset"))
    ap.add_argument("--input", default="marketing_requests.csv")
    ap.add_argument("--output", default=os.path.join(ROOT, "output.csv"))
    ap.add_argument("--traces", default=os.path.join(ROOT, "code", "traces", "agent_traces.jsonl"))
    a = ap.parse_args()
    raw = Raw(a.dataset)
    with open(os.path.join(a.dataset, a.input), encoding="utf-8", newline="") as fh:
        reqs = {r["case_id"]: r for r in csv.DictReader(fh)}
    data = open(a.output, "rb").read()
    contract = []
    if b"\r\n" in data:
        contract.append("uses CRLF line endings")
    with open(a.output, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        if reader.fieldnames != HEADER:
            contract.append("header does not match the contract")
    ids = [r["case_id"] for r in rows]
    full = os.path.abspath(a.output) == os.path.join(ROOT, "output.csv")
    if full and (len(ids) != len(reqs) or set(ids) != set(reqs)):
        contract.append(f"{len(ids)} rows for {len(reqs)} requests, {len(set(reqs) - set(ids))} missing")
    if len(set(ids)) != len(ids):
        contract.append("duplicate case_id")
    traces = {}
    if os.path.exists(a.traces):
        for line in open(a.traces, encoding="utf-8"):
            t = json.loads(line)
            traces[t["case_id"]] = t["trace"]
    results = [(r["case_id"], *judge(reqs[r["case_id"]], r, raw, traces.get(r["case_id"], []))) for r in rows]
    count = collections.Counter(v for _, v, _, _ in results)
    print("contract:", contract or "ok", "| verdicts:", dict(count))
    for cid, v, why, _ in results:
        if v != "PASS" and (not full or v == "FAIL"):
            print(f"  {cid} {v}: {'; '.join(why)[:300]}")
    if full:
        lines = ["# Evaluation", "", f"Independent check of `output.csv` against the raw tables. {len(rows)} scored cases.", "",
                 f"- File contract: {'; '.join(contract) if contract else 'header, case coverage, encoding and line endings are correct'}",
                 f"- PASS {count['PASS']}, REVIEW {count['REVIEW']}, FAIL {count['FAIL']}", "",
                 "PASS means no check found a problem. REVIEW means the plan respects every checked rule but its explanation needs a look.",
                 "FAIL means a checked rule is broken. These checks cannot prove that a creative judgement matches a human reviewer's.", "",
                 "| case_id | verdict | reason | steps checked |", "| --- | --- | --- | --- |"]
        for cid, v, why, steps in results:
            reason = "; ".join(why).replace("|", "/") or "evidence, numbers, limits and comparisons agree with the raw tables"
            lines.append(f"| {cid} | {v} | {reason} | {'; '.join(steps)} |")
        with open(os.path.join(HERE, "evaluation.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
