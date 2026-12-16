"""Budget and allocation engine. All arithmetic and every hard constraint live here.

Input: a verified evidence packet, structured directives (rules stated in the request
text) and creative gates (which ads satisfy a creative requirement, decided by the
multimodal investigation). Output: allocations plus a reason for every rejected option.
"""
from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict
from datetime import date, timedelta

from evidence import limit_stage, passes

EPS = 1e-9
WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
# Limit notes that only describe money or stock. Any other controlling note states a creative rule.
_PLAIN_NOTE = re.compile(
    r"^(placement approval for this variant|current signed spend clearance|current approved ceiling|approved local backup|"
    r"earlier|next|provisional|preliminary|revised placement clearance|signed indivisible booking|signed account finance|"
    r"signed placement clearance|signed northeast rollout|updated operations approval|the available stock|"
    r"both slots attach|.* operations cleared)", re.I)


def _num(s):
    return WORDS.get(s.lower()) if s.lower() in WORDS else float(s.replace(",", ""))


def directives(packet):
    """Rules stated in the request text, each with the exact quote that supports it."""
    q, as_of, d = packet["question"], packet["as_of"], {"quotes": {}}

    def keep(name, value, m):
        d[name] = value
        d["quotes"][name] = m.group(0)

    m = re.search(r"at least (\w+) confirmed outcomes", q)
    if m:
        keep("min_outcomes", int(_num(m.group(1))), m)
    m = re.search(r"shared cap covers (.*?) together", q)
    if m:
        ads = re.findall(r"ad_\d+", m.group(1))
        caps = [(x.group(1), float(x.group(2)), x.group(0)) for x in re.finditer(
            r"shared cap published and effective on (\d{4}-\d\d-\d\d) (?:was|is) \$(\d+(?:\.\d+)?)", q)]
        live = [c for c in caps if c[0] <= as_of]
        if live:
            best = max(live)
            d["shared_cap"] = {"ads": ads, "amount": best[1], "effective_on": best[0]}
            d["quotes"]["shared_cap"] = best[2]
    m = re.search(r"[Uu]se at most one|[Bb]ook at most one complete block|one more \$\d+ block", q)
    if m:
        keep("single_block", True, m)
    terms = {}
    for m in re.finditer(r"signed contribution terms published and effective on (\d{4}-\d\d-\d\d) are (.*?)\. ", q):
        if m.group(1) <= as_of:
            for amount, ad in re.findall(r"\$(\d+(?:\.\d+)?)(?: per qualifying \w+)? for (ad_\d+)", m.group(2)):
                terms[ad] = float(amount)
            d["quotes"]["contribution"] = m.group(0).strip()
    if terms:
        d["contribution"] = terms
    m = re.search(r"Placement approval requires the shipped creative to use (.*?)\. ", q)
    if m:
        keep("creative_requirement", m.group(1), m)
    m = re.search(r"[Rr]equire zero live-mode misroutes", q)
    if m:
        keep("zero_other_secondary", "live_mode_misrouting_rate", m)
    # A bounded audit: unresolved items can only move the rate inside a known range.
    m = re.search(r"fixed (\d+)-\w+ cohort: (\d+) have been adjudicated and (\w+) are unresolved", q)
    n = re.search(r"records (\d+) \w+ among the (\d+) adjudicated", q)
    if m and n:
        total, open_items, seen = int(m.group(1)), int(_num(m.group(3))), int(n.group(1))
        d["bounded_audit"] = {"denominator": total, "best": 100.0 * seen / total, "worst": 100.0 * (seen + open_items) / total,
                              "unresolved": open_items}
        d["quotes"]["bounded_audit"] = m.group(0)
    return d


def creative_requirement(packet, d):
    """Creative rule controlling today's placement, from the request or a limit in force."""
    if d.get("creative_requirement"):
        return {"text": d["creative_requirement"], "source_id": packet["case_id"]}
    for o in packet["options"]:
        note = o["limit_note"]
        if o["eligible"] and note and limit_stage(note) == "current" and not _PLAIN_NOTE.search(note):
            if re.search(r"names the other market", note):
                continue  # already enforced through its $0 cap
            return {"text": re.sub(r"^Cross-check this unit against the same placement sign-off\. ", "", note),
                    "source_id": o["limit_id"]}
    return None


def candidates(packet):
    """One candidate per ad and placement. Deliveries of the same ad in the same scope are pooled."""
    groups = defaultdict(list)
    for o in packet["options"]:
        groups[(o["ad_id"], o["scope_id"])].append(o)
    out = []
    for (ad, scope), rows in groups.items():
        c = dict(rows[0])
        c["deliveries"] = [r["delivery_id"] for r in rows]
        c["reports"] = [r["outcome_report"] for r in rows if r["outcome_report"]]
        c["secondary_reports"] = [r["secondary_report"] for r in rows if r["secondary_report"]]
        if len(rows) > 1:
            c["spend"] = sum(r["spend"] for r in rows)
            for status, fields in (("outcome_status", ["outcomes"]), ("secondary_status", ["secondary_num", "secondary_den"])):
                bad = [r[status] for r in rows if r[status] != "confirmed"]
                c[status] = bad[0] if bad else "confirmed"
                for f in fields:
                    c[f] = None if bad else sum(r[f] for r in rows)
            c["cost_per_outcome"] = c["spend"] / c["outcomes"] if c["outcomes"] else None
            c["secondary_rate"] = 100.0 * c["secondary_num"] / c["secondary_den"] if c["secondary_den"] else None
            c["meets_limit"] = passes(c["secondary_rate"], packet["operator"], packet["limit"])
        out.append(c)
    return out


def finance_terms(note):
    m = re.search(r"Contribution is \$(\d+(?:\.\d+)?) per qualifying", note or "")
    return float(m.group(1)) if m else None


def allocate(packet, d, gates=None):
    """Return {allocations, rejected, candidates, unallocated, projection}."""
    gates = gates or {}
    budget, rejected, pool = packet["budget"], [], []
    cands = candidates(packet)
    bounded = d.get("bounded_audit")
    for c in cands:
        why = None
        if bounded and c["eligible"] and c["secondary_status"] == "pending" and c["secondary_den"] == bounded["denominator"]:
            c["secondary_bounds"] = [bounded["best"], bounded["worst"]]
            if passes(bounded["worst"], packet["operator"], packet["limit"]):
                c["meets_limit"] = True
        if not c["eligible"]:
            why = "scope is not eligible for this booking"
        elif c["scope_cap"] is not None and c["scope_cap"] <= 0:
            why = "the placement has no spend room ($0 cap)"
        elif c["ad_cap"] is not None and c["ad_cap"] <= 0:
            why = "the ad has a $0 cap in this placement"
        elif c["outcome_status"] != "confirmed":
            why = f"qualifying outcome is {c['outcome_status']}"
        elif not c["outcomes"]:
            why = "settled count of zero qualifying outcomes"
        elif c["outcomes"] < d.get("min_outcomes", 0):
            why = f"{c['outcomes']} confirmed outcomes is below the required {d['min_outcomes']}"
        elif c["meets_limit"] is None:
            why = f"secondary metric is {c['secondary_status']}"
        elif not c["meets_limit"]:
            why = f"secondary rate {c['secondary_rate']:.2f}% misses the {packet['operator']} {packet['limit']:g}% limit"
        elif gates.get(c["ad_id"]) is False:
            why = "the creative does not meet the placement's creative requirement"
        else:
            for x in c["other_secondary"]:
                if x["metric"] == d.get("zero_other_secondary") and (x["status"] != "confirmed" or x["numerator"]):
                    why = f"{x['metric']} is not a clean zero"
        c["contribution"] = d.get("contribution", {}).get(c["ad_id"]) or finance_terms(c["limit_note"])
        if why is None and packet["objective"] == "net_value" and not d.get("single_block") and packet["outcome_value"]:
            if packet["outcome_value"] - packet["incentive"] <= c["cost_per_outcome"]:
                why = "net value per qualifying outcome is not positive"
        if why:
            rejected.append({"ad_id": c["ad_id"], "scope_id": c["scope_id"], "reason": why})
        else:
            pool.append(c)

    if d.get("single_block"):
        alloc, projection = _single_block(packet, d, pool, rejected)
    else:
        alloc, projection = _greedy(packet, d, pool), None
    used = sum(a["allocation_usd"] for a in alloc)
    return {"allocations": alloc, "unallocated": _money(budget - used), "rejected": rejected,
            "candidates": cands, "projection": projection}


def rank_key(packet, c):
    if c["contribution"]:
        return (-(c["contribution"] * c["outcomes"]) / c["spend"], c["ad_id"])
    return (c["cost_per_outcome"], c["ad_id"])


def _greedy(packet, d, pool):
    left, used, alloc = packet["budget"], defaultdict(float), []
    shared = dict(d["shared_cap"]) if d.get("shared_cap") else None
    for c in sorted(pool, key=lambda c: rank_key(packet, c)):
        room = [left]
        if c["scope_cap"] is not None:
            room.append(c["scope_cap"] - used[c["scope_id"]])
        if c["ad_cap"] is not None:
            room.append(c["ad_cap"])
        if c["capacity"] is not None:
            room.append(c["capacity"] * c["cost_per_outcome"])
        if shared and c["ad_id"] in shared["ads"]:
            room.append(shared["amount"])
        amount = math.floor(min(room) * 100 + 1e-6) / 100
        if amount <= 0:
            continue
        left -= amount
        used[c["scope_id"]] += amount
        if shared and c["ad_id"] in shared["ads"]:
            shared["amount"] -= amount
        alloc.append({"ad_id": c["ad_id"], "scope_id": c["scope_id"], "allocation_usd": _money(amount)})
    return alloc


def _single_block(packet, d, pool, rejected):
    """Indivisible reservations: project whole outcomes, then take at most one."""
    best, projection = None, []
    for c in pool:
        price = c["ad_cap"] if c["ad_cap"] is not None else min(x for x in (packet["budget"], c["scope_cap"]) if x is not None)
        if price > packet["budget"] + EPS or (c["scope_cap"] is not None and price > c["scope_cap"] + EPS):
            rejected.append({"ad_id": c["ad_id"], "scope_id": c["scope_id"], "reason": f"${price:g} block does not fit"})
            continue
        n = math.floor(price * c["outcomes"] / c["spend"] + EPS)
        row = {"ad_id": c["ad_id"], "scope_id": c["scope_id"], "price": price, "projected_outcomes": n}
        value = c["contribution"] if c["contribution"] is not None else packet["outcome_value"]
        if packet["objective"] == "net_value" or d.get("contribution"):
            if value is None:
                continue
            row["contribution_per_outcome"] = value
            row["incentive"] = packet["incentive"]
            row["net_value"] = round(n * (value - packet["incentive"]) - price, 2)
            score = row["net_value"]
            if score <= 0:
                rejected.append({"ad_id": c["ad_id"], "scope_id": c["scope_id"], "reason": f"projected net value ${score:g} is not positive"})
                projection.append(row)
                continue
        else:
            score = n
        projection.append(row)
        if best is None or (score, -price) > best[0]:
            best = ((score, -price), row)
    if not best:
        return [], projection
    r = best[1]
    return [{"ad_id": r["ad_id"], "scope_id": r["scope_id"], "allocation_usd": _money(r["price"])}], projection


def choose_fixed_options(options, budget, operator, limit, caps, per_scope_limit=None):
    """Best subset of fixed, non-proratable booking options.

    options: [{name, buys:[{ad_id, scope_id, spend, outcomes, sec_num, sec_den}], excludes:[names]}]
    caps: {(ad_id, scope_id): max spend}
    """
    best = None
    for r in range(1, len(options) + 1):
        for combo in itertools.combinations(options, r):
            names = {o["name"] for o in combo}
            if any(set(o.get("excludes", [])) & names for o in combo):
                continue
            spend = defaultdict(float)
            for b in (b for o in combo for b in o["buys"]):
                spend[(b["ad_id"], b["scope_id"])] += b["spend"]
            total = sum(spend.values())
            if total > budget + EPS or any(v > caps.get(k, 0) + EPS for k, v in spend.items()):
                continue
            buys = [b for o in combo for b in o["buys"]]
            rate = 100.0 * sum(b["sec_num"] for b in buys) / sum(b["sec_den"] for b in buys)
            if not passes(rate, operator, limit):
                continue
            if per_scope_limit is not None:
                by = defaultdict(lambda: [0, 0])
                for b in buys:
                    by[b["scope_id"]][0] += b["sec_num"]
                    by[b["scope_id"]][1] += b["sec_den"]
                if not all(passes(100.0 * n / m, operator, per_scope_limit) for n, m in by.values()):
                    continue
            score = (sum(b["outcomes"] for b in buys), -total)
            if best is None or score > best[0]:
                best = (score, sorted(names), dict(spend), rate)
    return best


def test_feasibility(q, available, start=None, deadline=None):
    """Cost and timing of a proposed two-arm test. q holds the quoted terms."""
    media = q.get("media_total_usd") or 2 * q["media_per_arm_usd"]
    cost = media + q.get("setup_fee_usd", 0)
    r = {"estimated_cost_usd": _money(cost), "available_for_test_usd": _money(available), "fits_budget": cost <= available + EPS}
    if q.get("min_per_arm") and q.get("per_arm_per_day") and start:
        days = math.ceil(q["min_per_arm"] / q["per_arm_per_day"])
        ready = date.fromisoformat(start) + timedelta(days=days + q.get("review_days", 0))
        r.update(delivery_days=days, result_date=ready.isoformat(), sample_size_per_arm=q["min_per_arm"])
        if q.get("available_per_arm") is not None:
            r["sample_available"] = q["available_per_arm"] >= q["min_per_arm"]
        if deadline:
            r["fits_deadline"] = ready <= date.fromisoformat(deadline)
    return r


def check_constraints(packet, d, allocations, gates=None):
    """Independent hard-constraint check on a finished allocation. Returns violations."""
    bad, scope_caps = [], {s["scope_id"]: s for s in packet["scopes"]}
    total = sum(a["allocation_usd"] for a in allocations)
    if total > packet["budget"] + 0.005:
        bad.append("budget exceeded")
    by_scope = defaultdict(float)
    cands = {(c["ad_id"], c["scope_id"]): c for c in candidates(packet)}
    for a in allocations:
        c, s = cands.get((a["ad_id"], a["scope_id"])), scope_caps.get(a["scope_id"])
        if not s or not s["eligible"]:
            bad.append(f"{a['scope_id']} is not eligible")
            continue
        by_scope[a["scope_id"]] += a["allocation_usd"]
        if not c:
            bad.append(f"{a['ad_id']} has no evidence in {a['scope_id']}")
            continue
        if c["ad_cap"] is not None and a["allocation_usd"] > c["ad_cap"] + 0.005:
            bad.append(f"{a['ad_id']} exceeds its ad cap")
        if c["outcome_status"] != "confirmed" or not c["outcomes"]:
            bad.append(f"{a['ad_id']} has no confirmed outcomes")
        bound = d.get("bounded_audit")
        ok = c["meets_limit"] or (bound and passes(bound["worst"], packet["operator"], packet["limit"]))
        if not ok:
            bad.append(f"{a['ad_id']} does not clear the secondary limit")
        if (gates or {}).get(a["ad_id"]) is False:
            bad.append(f"{a['ad_id']} fails the creative requirement")
    for sid, v in by_scope.items():
        cap = scope_caps[sid]["max_spend_usd"]
        if cap is not None and v > cap + 0.005:
            bad.append(f"{sid} exceeds its scope cap")
    sc = d.get("shared_cap")
    if sc and sum(a["allocation_usd"] for a in allocations if a["ad_id"] in sc["ads"]) > sc["amount"] + 0.005:
        bad.append("shared cap exceeded")
    if d.get("single_block") and len(allocations) > 1:
        bad.append("more than one indivisible block booked")
    return bad


def _money(x):
    x = round(x + 0.0, 2)
    return int(x) if x == int(x) else x
