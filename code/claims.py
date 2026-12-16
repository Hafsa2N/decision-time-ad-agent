"""Claim licences and flip points.

A record is not simply valid or invalid: it is valid FOR a claim. The same test can justify
funding an ad without justifying credit for the edit inside it. This module states what each
comparison may be used to claim, and calculates exactly what would change today's plan.
"""
from __future__ import annotations

import math

from evidence import passes


def licence(test, packet, store, funded):
    """What a completed comparison supports. Derived from structure, not from its own headline."""
    arms = list(test["arms"].values())
    a, b = arms[0], arms[-1]
    changed = []
    if a["copy"] != b["copy"]:
        changed.append("copy")
    if a["cta"] != b["cta"]:
        changed.append("call to action")
    if store.ads[a["ad_id"]]["media_path"] != store.ads[b["ad_id"]]["media_path"]:
        changed.append("image or video asset")
    window = lambda x: {(g["segment_start_ms"], g["segment_end_ms"]) for o in packet["options"]
                        if o["ad_id"] == x["ad_id"] for g in o["segments"]}
    if window(a) != window(b):
        changed.append("served playback window")
    outside = sorted(d for x in arms for d in x["excluded_deliveries"])
    unsettled = [k for k, x in test["arms"].items() if x["outcome_status"] != "confirmed"]
    unreviewed = [k for k, x in test["arms"].items() if x["secondary_rate_pct"] is None]
    if outside:
        credit, why = "none", f"{', '.join(outside)} ran outside the assigned panel, so the arms were not comparable"
    elif unsettled:
        credit, why = "none", f"qualifying outcomes for {', '.join(unsettled)} have not settled"
    elif len(changed) == 1:
        credit, why = "single element", f"only the {changed[0]} changed between randomized arms"
    else:
        credit, why = "whole ad only", f"{len(changed)} things changed together: {', '.join(changed)}"
    priced = [(x["cost_per_outcome"], k) for k, x in test["arms"].items() if x["cost_per_outcome"] is not None]
    best = min(priced)[1] if priced and not outside and not unsettled else None
    return {"changed_elements": changed, "credit": credit, "credit_reason": why, "cheaper_arm": best,
            "cheaper_arm_funded_today": None if best is None else test["arms"][best]["ad_id"] in funded,
            "secondary_not_settled": unreviewed}


def _max_bad(den, operator, limit):
    """Largest count of failures (<=) or smallest count of passes (>=) that still clears the limit."""
    if operator == "<=":
        return math.floor(den * limit / 100 + 1e-9)
    return math.ceil(den * limit / 100 - 1e-9)


def flip_points(packet, result):
    """Exact conditions that would change the plan, for the options that matter."""
    op, lim = packet["operator"], packet["limit"]
    funded = {(a["ad_id"], a["scope_id"]): a["allocation_usd"] for a in result["allocations"]}
    why = {(r["ad_id"], r["scope_id"]): r["reason"] for r in result["rejected"]}
    live = [c for c in result["candidates"] if c["eligible"]]
    costs = [c["cost_per_outcome"] for c in live if (c["ad_id"], c["scope_id"]) in funded and c["cost_per_outcome"]]
    out = []
    for c in live:
        key, den, num = (c["ad_id"], c["scope_id"]), c["secondary_den"], c["secondary_num"]
        row = {"ad_id": c["ad_id"], "scope_id": c["scope_id"], "market": c["region"]}
        if key in funded:
            if den and num is not None:
                edge = _max_bad(den, op, lim)
                spare = edge - num if op == "<=" else num - edge
                step = num + 1 if op == "<=" else num - 1
                row.update(role="funded", secondary_count=f"{num} of {den}", further_failures_tolerated=spare,
                           rate_after_one_more_failure_pct=round(100.0 * step / den, 2),
                           cushion_points=round(abs(lim - c["secondary_rate"]), 2))
            caps = [x for x in (c["scope_cap"], c["ad_cap"]) if x is not None]
            if caps:
                row["room_left_under_its_caps_usd"] = round(min(caps) - funded[key], 2)
        elif c["secondary_status"] == "pending" and c["outcomes"]:
            row.update(role="pending", blocked_by=why.get(key), cost_per_outcome=round(c["cost_per_outcome"], 2), expected_on=c["secondary_settles_on"],
                       arrives_by_decision_deadline=bool(c["secondary_settles_on"]) and c["secondary_settles_on"] <= packet["decision_deadline"],
                       would_be_cheaper_if_it_cleared=bool(costs) and c["cost_per_outcome"] < min(costs))
            if den:
                row["needs"] = f"{'at most' if op == '<=' else 'at least'} {_max_bad(den, op, lim)} of {den} to clear {op} {lim:g}%"
        elif c["meets_limit"] is False and den:
            row.update(role="failed limit", secondary_count=f"{num} of {den}", secondary_rate_pct=round(c["secondary_rate"], 2),
                       points_from_limit=round(abs(c["secondary_rate"] - lim), 2),
                       needed=f"{'at most' if op == '<=' else 'at least'} {_max_bad(den, op, lim)} of {den}",
                       cheaper_than_funded=bool(costs and c["cost_per_outcome"]) and c["cost_per_outcome"] < min(costs))
        else:
            row.update(role="not funded", blocked_by=why.get(key) or "a better-ranked option used the available budget or block")
        out.append(row)
    return out


def best_excluded(packet, result):
    """The tempting number that cannot be booked, if it beats everything bookable."""
    cost = lambda c: c["cost_per_outcome"] or math.inf
    live = [cost(c) for c in result["candidates"] if c["eligible"]]
    out = [c for c in result["candidates"] if not c["eligible"] and c["cost_per_outcome"] and cost(c) < min(live, default=math.inf)]
    if not out:
        return None
    c = min(out, key=cost)
    s = next(s for s in packet["scopes"] if s["scope_id"] == c["scope_id"])
    return {"ad_id": c["ad_id"], "scope_id": c["scope_id"], "market": c["region"], "cost_per_outcome": round(c["cost_per_outcome"], 2),
            "why_it_cannot_take_budget": "this scope is not eligible", "audience": s["audience"], "os": s["os"]}
