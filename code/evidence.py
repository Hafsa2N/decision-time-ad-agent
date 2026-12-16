"""Decision-Time Evidence Engine.

Reconstructs what was true and authoritative at a request's `as_of` date.
Every raw record touched by a case gets exactly one disposition plus a reason, so
the agent works from a verified packet instead of interpreting raw rows.

Nothing here depends on a case ID, an ad ID or an expected answer.
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
from collections import defaultdict

# Record dispositions
ADMITTED = "admitted"                    # the authoritative record for its claim
SUPERSEDED = "superseded"                # an admissible newer record replaced it
FUTURE_PUBLICATION = "not_yet_published"  # reported after as_of
FUTURE_EFFECTIVE = "not_yet_effective"    # visible, but takes effect after as_of
NON_AUTHORITATIVE = "non_authoritative"  # dashboard, deck, provisional, operational
PENDING = "pending"                      # visible, but has not settled
CONTEXT = "context"                      # funnel / peer information, never a decision metric

DATASETS = ["ads", "case_scopes", "delivery_report", "outcome_reports",
            "secondary_reports", "ad_limits", "ab_tests", "video_segment_metrics"]

# Cues describing HOW a number was produced. They classify the source, not the case.
_WEAK = [
    (r"operational dashboard|dashboard placeholder|planning deck|planning attribution", "unsigned dashboard or planning label"),
    (r"^provisional|provisional browser", "provisional count"),
    (r"reconciliation pending|still open", "reconciliation has not finished"),
    (r"partial export|final day is incomplete|first six hours", "partial measurement window"),
]
_STRONG = r"signed|final unique|final attributed|^reconciled|reconciled unique"


def classify_authority(text):
    """Return (level, reason): level is 'signed', 'standard' or 'weak'."""
    t = (text or "").strip().lower()
    for pattern, reason in _WEAK:
        # "Dashboard placeholder. The signed report controls" is still a placeholder.
        if re.search(pattern, t):
            return "weak", reason
    if re.search(_STRONG, t):
        return "signed", "signed or final reconciliation"
    return "standard", "standard settled report"


def limit_stage(text):
    """Classify a limit note's own description of itself."""
    t = (text or "").lower()
    if re.search(r"^(earlier )?provisional|^preliminary|superseded by the signed|^the unsigned", t):
        return "provisional"
    if re.search(r"^next|not approved for the current|too late to use", t):
        return "next_window"
    return "current"


class Store:
    """Read-only access to the kickoff dataset."""

    def __init__(self, dataset):
        self.dataset = dataset
        t = {}
        for name in DATASETS:
            path = os.path.abspath(os.path.join(dataset, name + ".sqlite")).replace("\\", "/")
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            t[name] = [dict(r) for r in con.execute(f'SELECT * FROM "{name}"')]
            con.close()
        self.ads = {a["ad_id"]: a for a in t["ads"]}
        self.scopes = {s["scope_id"]: s for s in t["case_scopes"]}
        self.deliveries = {d["delivery_id"]: d for d in t["delivery_report"]}
        self.scopes_by_case = _group(t["case_scopes"], "case_id")
        self.deliv_by_scope = _group(t["delivery_report"], "scope_id")
        self.outcomes = _group(t["outcome_reports"], "delivery_id")
        self.secondary = _group(t["secondary_reports"], "delivery_id")
        self.limits = _group(t["ad_limits"], "scope_id")
        self.ab_by_delivery = _group(t["ab_tests"], "delivery_id")
        self.ab_by_test = _group(t["ab_tests"], "comparison_id")
        self.segments = _group(t["video_segment_metrics"], "delivery_id")
        self.briefs = {}
        folder = os.path.join(dataset, "campaign_briefs")
        for f in sorted(os.listdir(folder)):
            text = open(os.path.join(folder, f), encoding="utf-8").read()
            m = re.search(r"campaign_\d+", text)
            if m:
                self.briefs[m.group(0)] = text

    def requests(self, filename):
        with open(os.path.join(self.dataset, filename), encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def media(self, ad_id):
        raw = self.ads[ad_id]["media_path"] or ""
        return [p.strip() for p in raw.splitlines() if p.strip()]


def _group(rows, key):
    d = defaultdict(list)
    for r in rows:
        d[r[key]].append(r)
    return d


def _log(ledger, kind, rec_id, rec, disposition, reason):
    ledger.append({"kind": kind, "id": rec_id, "reported_on": rec.get("reported_on"),
                   "effective_on": rec.get("effective_on"), "disposition": disposition, "reason": reason})


def resolve_snapshots(rows, as_of, value_key, text_key, kind, ledger):
    """Pick the authoritative snapshot visible at as_of. Returns (record, status).

    Order: visible -> strongest authority present -> latest publication.
    Weak sources never establish a confirmed value.
    """
    visible = []
    for r in rows:
        if r["reported_on"] > as_of:
            _log(ledger, kind, r["report_id"], r, FUTURE_PUBLICATION, f"published {r['reported_on']}, after the {as_of} cutoff")
        else:
            visible.append(r)
    if not visible:
        return None, "unavailable"
    strong, weak, pend = [], [], []
    for r in visible:
        level, why = classify_authority(r.get(text_key)) if text_key else ("standard", "")
        if r[value_key] is None:
            pend.append(r)
        elif level == "weak":
            weak.append((r, why))
        else:
            strong.append(r)
    for r, why in weak:
        _log(ledger, kind, r["report_id"], r, NON_AUTHORITATIVE, why)
    newest_pending = max(pend, key=lambda r: r["reported_on"]) if pend else None
    if strong:
        best = max(strong, key=lambda r: r["reported_on"])
        if newest_pending and newest_pending["reported_on"] > best["reported_on"]:
            # A newer open review means the earlier number is no longer settled.
            for r in strong:
                _log(ledger, kind, r["report_id"], r, SUPERSEDED, "a newer review of this cohort is still open")
            _log(ledger, kind, newest_pending["report_id"], newest_pending, PENDING, f"expected {newest_pending['settles_on']}")
            return newest_pending, "pending"
        for r in strong:
            if r is best:
                _log(ledger, kind, r["report_id"], r, ADMITTED, "latest authoritative snapshot at the cutoff")
            else:
                _log(ledger, kind, r["report_id"], r, SUPERSEDED, f"replaced by {best['report_id']}")
        for r in pend:
            _log(ledger, kind, r["report_id"], r, SUPERSEDED, f"settled by {best['report_id']}")
        return best, "confirmed"
    if newest_pending:
        _log(ledger, kind, newest_pending["report_id"], newest_pending, PENDING, f"expected {newest_pending['settles_on']}")
        return newest_pending, "pending"
    return None, "unavailable"


def resolve_limit(rows, as_of, ledger):
    """Controlling limit for one scope+ad: published and effective by as_of, latest effective."""
    live = []
    for r in rows:
        if r["reported_on"] > as_of:
            _log(ledger, "ad_limit", r["limit_id"], r, FUTURE_PUBLICATION, f"published {r['reported_on']}, after the cutoff")
        elif r["effective_on"] > as_of:
            _log(ledger, "ad_limit", r["limit_id"], r, FUTURE_EFFECTIVE, f"takes effect {r['effective_on']}, after the cutoff")
        elif limit_stage(r["reason"]) == "next_window":
            _log(ledger, "ad_limit", r["limit_id"], r, NON_AUTHORITATIVE, "the note says it is for a later booking")
        else:
            live.append(r)
    if not live:
        return None
    best = max(live, key=lambda r: (limit_stage(r["reason"]) == "current", r["effective_on"], r["reported_on"]))
    for r in live:
        if r is best:
            _log(ledger, "ad_limit", r["limit_id"], r, ADMITTED, "controlling limit at the cutoff")
        else:
            _log(ledger, "ad_limit", r["limit_id"], r, SUPERSEDED, f"replaced by {best['limit_id']}")
    return best


def passes(value, operator, limit):
    if value is None:
        return None
    return value <= limit + 1e-9 if operator == "<=" else value >= limit - 1e-9


def build_packet(store, req):
    """Verified evidence packet for one request."""
    as_of = req["as_of"]
    operator, limit = req["secondary_operator"], float(req["secondary_limit_pct"])
    ledger, scopes, options = [], [], []
    for s in store.scopes_by_case[req["case_id"]]:
        cap = s["max_spend_usd"]
        scopes.append({k: s[k] for k in ("scope_id", "country", "region", "audience", "platform", "channel",
                                         "device", "os", "language", "age_band", "eligible", "max_spend_usd")})
        limit_rows = _group(store.limits[s["scope_id"]], "ad_id")
        resolved = {ad: resolve_limit(rows, as_of, ledger) for ad, rows in limit_rows.items()}
        for d in store.deliv_by_scope[s["scope_id"]]:
            did = d["delivery_id"]
            out_rows = []
            for r in store.outcomes[did]:
                if r["event"] == req["success_event"] and r["stage"] == "outcome":
                    out_rows.append(r)
                else:
                    when = FUTURE_PUBLICATION if r["reported_on"] > as_of else CONTEXT
                    _log(ledger, "outcome_report", r["report_id"], r, when, f"{r['event']} is not the qualifying outcome")
            outcome, o_status = resolve_snapshots(out_rows, as_of, "count", "measurement_definition", "outcome_report", ledger)
            by_metric = _group(store.secondary[did], "metric")
            sec, s_status = resolve_snapshots(by_metric.get(req["secondary_metric"], []), as_of,
                                              "numerator", None, "secondary_report", ledger)
            extra = []
            for m, rows in by_metric.items():
                if m != req["secondary_metric"]:
                    r, st = resolve_snapshots(rows, as_of, "numerator", None, "secondary_report", ledger)
                    if r:
                        extra.append({"metric": m, "numerator": r["numerator"], "denominator": r["denominator"],
                                      "status": st, "report_id": r["report_id"], "reported_on": r["reported_on"]})
            count = outcome["count"] if outcome and o_status == "confirmed" else None
            rate = None
            if s_status == "confirmed":
                if sec["denominator"]:
                    rate = 100.0 * sec["numerator"] / sec["denominator"]
                else:
                    s_status = "unavailable"
            lim = resolved.get(d["ad_id"])
            segs = [g for g in store.segments[did] if g["reported_on"] <= as_of]
            options.append({
                "delivery_id": did, "ad_id": d["ad_id"], "scope_id": s["scope_id"], "region": s["region"],
                "delivery_date": d["delivery_date"], "eligible": bool(s["eligible"]), "scope_cap": cap,
                "spend": d["spend_usd"], "impressions": d["impressions"], "clicks": d["clicks"],
                "outcomes": count, "outcome_status": o_status,
                "outcome_report": outcome["report_id"] if outcome else None,
                "outcome_settles_on": outcome["settles_on"] if outcome else None,
                "cost_per_outcome": d["spend_usd"] / count if count else None,
                "secondary_num": sec["numerator"] if sec else None, "secondary_den": sec["denominator"] if sec else None,
                "secondary_rate": rate, "secondary_status": s_status,
                "secondary_report": sec["report_id"] if sec else None,
                "secondary_settles_on": sec["settles_on"] if sec else None,
                "secondary_window_days": sec["window_days"] if sec else None,
                "meets_limit": passes(rate, operator, limit), "other_secondary": extra,
                "limit_id": lim["limit_id"] if lim else None, "ad_cap": lim["max_spend_usd"] if lim else None,
                "capacity": lim["remaining_capacity"] if lim else None, "limit_note": lim["reason"] if lim else None,
                "funnel": [{"event": r["event"], "count": r["count"], "report_id": r["report_id"]}
                           for r in store.outcomes[did] if r["stage"] == "funnel" and r["reported_on"] <= as_of],
                "segments": [{k: g[k] for k in ("segment_report_id", "segment_start_ms", "segment_end_ms",
                                                "playbacks_at_start", "playbacks_at_end", "cta_clicks")} for g in segs],
            })
    return {"case_id": req["case_id"], "campaign_id": req["campaign_id"], "as_of": as_of,
            "budget": float(req["budget_usd"]), "objective": req["objective"], "success_event": req["success_event"],
            "secondary_metric": req["secondary_metric"], "operator": operator, "limit": limit,
            "outcome_value": float(req["outcome_value_usd"]) if req.get("outcome_value_usd") else None,
            "incentive": float(req["incentive_cost_usd"]) if req.get("incentive_cost_usd") else 0.0,
            "question": req["question"], "decision_deadline": req["decision_deadline"],
            "scopes": scopes, "options": options, "comparisons": comparisons(store, req, as_of), "ledger": ledger}


def comparisons(store, req, as_of):
    ids = {t["comparison_id"] for s in store.scopes_by_case[req["case_id"]]
           for d in store.deliv_by_scope[s["scope_id"]] for t in store.ab_by_delivery[d["delivery_id"]]}
    out = []
    for cid in sorted(ids):
        rows = store.ab_by_test[cid]
        if any(r["reported_on"] > as_of for r in rows):
            continue
        arms = defaultdict(list)
        for r in rows:
            arms[r["arm_id"]].append(r)
        out.append({"comparison_id": cid, "reported_on": rows[0]["reported_on"],
                    "arms": {a: [{"delivery_id": r["delivery_id"], "assignment": r["assignment_method"],
                                  "changed": r["changed_element"], "held_fixed": r["held_fixed"]} for r in v]
                             for a, v in sorted(arms.items())}})
    return out
