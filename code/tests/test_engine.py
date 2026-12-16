"""Regression tests on real cases plus adversarial tests on synthetic evidence.

Real cases are looked up only to exercise a trap type found during discovery.
The engine itself contains no case IDs or answers.
"""
import copy, csv, json, os, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "code"))
from evidence import Store, build_packet, classify_authority, resolve_limit, resolve_snapshots
from allocate import (allocate, candidates, check_constraints, choose_fixed_options, creative_requirement,
                      directives, test_feasibility as feasibility)

S = Store(os.path.join(ROOT, "dataset"))
Q = {q["case_id"]: q for f in ("marketing_requests.csv", "sample_marketing_requests.csv") for q in S.requests(f)}


def run(case, gates=None):
    p = build_packet(S, Q[case]); d = directives(p); r = allocate(p, d, gates)
    return p, d, r, {a["ad_id"]: a["allocation_usd"] for a in r["allocations"]}


def snap(i, n, on, text="", settles=None):
    return {"report_id": i, "count": n, "reported_on": on, "measurement_definition": text, "settles_on": settles}


class Samples(unittest.TestCase):
    def test_all_samples(self):
        for g in S.requests("sample_output.csv"):
            p, d, r, _ = run(g["case_id"])
            want = {(a["ad_variant_id"], a["scope"]["scope_id"]): a["allocation_usd"] for a in json.loads(g["allocations_json"])}
            got = {(a["ad_id"], a["scope_id"]): a["allocation_usd"] for a in r["allocations"]}
            self.assertEqual(want, got, g["case_id"])


class RealTraps(unittest.TestCase):
    def test_signed_count_beats_newer_dashboard(self):
        p, _, r, a = run("case_323")
        self.assertEqual([o["outcomes"] for o in p["options"] if o["eligible"]], [13, 17])
        self.assertEqual(a, {"ad_05": 120})

    def test_correction_after_cutoff_is_ignored(self):
        p, *_ = run("case_65")
        self.assertEqual(p["options"][0]["outcomes"], 69)

    def test_shared_cap_binds_both_ads(self):
        *_, a = run("case_207")
        self.assertEqual(a, {"ad_131": 70, "ad_132": 35})

    def test_block_is_never_split(self):
        *_, a = run("case_54")
        self.assertEqual(a, {"ad_41": 150})

    def test_negative_net_value_is_not_booked(self):
        _, _, r, a = run("case_470")
        self.assertEqual((a, r["unallocated"]), ({}, 135))

    def test_split_arm_is_pooled_before_limit_check(self):
        _, _, r, a = run("case_161")
        self.assertEqual(a, {"ad_92": 125})

    def test_bounded_audit_uses_worst_case(self):
        *_, a = run("case_642")
        self.assertEqual(a, {"ad_191": 140})

    def test_pending_treatment_is_not_funded(self):
        self.assertEqual(run("case_85")[3], {"ad_97": 130})
        self.assertEqual(run("case_58")[3], {"ad_131": 120})

    def test_refill_outside_panel_is_not_credited(self):
        self.assertEqual(run("case_596")[3], {"ad_41": 160})

    def test_creative_gate_breaks_a_tie(self):
        self.assertEqual(run("case_516", {"ad_09": False, "ad_11": True})[3], {"ad_11": 125})

    def test_future_creative_rule_is_not_used(self):
        p, d, *_ = run("case_101")
        self.assertIn("single served cocoa-topped cup", creative_requirement(p, d)["text"])


class Adversarial(unittest.TestCase):
    def test_newer_weak_source_loses(self):
        rows = [snap("a", 10, "2026-01-01", "Signed review"), snap("b", 99, "2026-01-05", "Operational dashboard export.")]
        log = []
        r, st = resolve_snapshots(rows, "2026-01-06", "count", "measurement_definition", "outcome_report", log)
        self.assertEqual((r["report_id"], st), ("a", "confirmed"))
        self.assertEqual({x["id"]: x["disposition"] for x in log}, {"a": "admitted", "b": "non_authoritative"})

    def test_only_weak_source_is_unavailable(self):
        self.assertEqual(resolve_snapshots([snap("b", 99, "2026-01-05", "Planning deck labels")], "2026-01-06",
                                           "count", "measurement_definition", "x", [])[1], "unavailable")

    def test_cutoff_is_inclusive(self):
        rows = [snap("a", 10, "2026-01-01"), snap("b", 7, "2026-01-06")]
        pick = lambda d: resolve_snapshots(rows, d, "count", "measurement_definition", "x", [])[0]["count"]
        self.assertEqual((pick("2026-01-06"), pick("2026-01-05")), (7, 10))

    def test_reopened_review_blocks_old_number(self):
        rows = [snap("a", 10, "2026-01-01"), snap("b", None, "2026-01-04", "", "2026-01-09")]
        self.assertEqual(resolve_snapshots(rows, "2026-01-05", "count", "measurement_definition", "x", [])[1], "pending")

    def test_visible_limit_that_is_not_effective_yet(self):
        base = {"max_spend_usd": 50, "remaining_capacity": None, "reason": "Current signed spend clearance"}
        rows = [dict(base, limit_id="l1", reported_on="2026-01-01", effective_on="2026-01-01"),
                dict(base, limit_id="l2", reported_on="2026-01-02", effective_on="2026-01-09", max_spend_usd=500)]
        self.assertEqual(resolve_limit(rows, "2026-01-05", [])["limit_id"], "l1")

    def test_constraint_checker_catches_bad_plans(self):
        p, d, r, _ = run("case_207")
        good = r["allocations"]
        self.assertEqual(check_constraints(p, d, good), [])
        for change in ({"allocation_usd": 9999}, {"scope_id": "scope_0"}):
            bad = copy.deepcopy(good); bad[0].update(change)
            self.assertTrue(check_constraints(p, d, bad))

    def test_fixed_options_respect_exclusion_cap_and_pooled_rate(self):
        b = lambda ad, s, n, x, y: {"ad_id": ad, "scope_id": "s", "spend": s, "outcomes": n, "sec_num": x, "sec_den": y}
        o = [{"name": "A", "buys": [b("a", 60, 12, 3, 20)]}, {"name": "B", "buys": [b("b", 60, 8, 1, 20)]},
             {"name": "C", "buys": [b("a", 42, 10, 1, 12), b("b", 58, 7, 1, 18)], "excludes": ["A", "B"]}]
        caps = {(a, x): 100 for a in "ab" for x in "sSB"}
        self.assertIsNone(choose_fixed_options(o, 120, "<=", 10, {}))  # unknown placements are never booked
        self.assertEqual(choose_fixed_options(o, 120, "<=", 10, caps)[1], ["A", "B"])
        self.assertEqual(choose_fixed_options(o, 119, "<=", 10, caps)[1], ["C"])
        for x, sc in ((o[0], ["S"]), (o[1], ["B"]), (o[2], ["S", "B"])):
            for buy, z in zip(x["buys"], sc):
                buy["scope_id"] = z
        self.assertEqual(choose_fixed_options(o, 120, "<=", 10, caps, per_scope_limit=12)[1], ["C"])

    def test_test_cost_and_timing(self):
        r = feasibility({"media_per_arm_usd": 22, "setup_fee_usd": 6, "min_per_arm": 15, "available_per_arm": 34,
                         "per_arm_per_day": 18, "review_days": 2}, 51, "2026-01-28", "2026-01-31")
        self.assertEqual((r["estimated_cost_usd"], r["fits_budget"], r["result_date"], r["fits_deadline"]), (50, True, "2026-01-31", True))


class Invariants(unittest.TestCase):
    def test_every_scored_plan_is_feasible_and_cites_no_future_record(self):
        for q in S.requests("marketing_requests.csv"):
            p = build_packet(S, q); d = directives(p); r = allocate(p, d)
            self.assertEqual(check_constraints(p, d, r["allocations"]), [], q["case_id"])
            self.assertAlmostEqual(sum(a["allocation_usd"] for a in r["allocations"]) + r["unallocated"], p["budget"], 2)
            admitted = [x for x in p["ledger"] if x["disposition"] == "admitted"]
            self.assertTrue(all(x["reported_on"] <= p["as_of"] for x in admitted), q["case_id"])


class PackageValidation(unittest.TestCase):
    """Regression: a lighter model once returned blank numbers and invented ads for fixed packages."""

    def test_packages(self):
        from agent import valid_packages
        buy = {"ad_id": "A", "region": "X", "spend": 60, "outcomes": 12, "sec_num": 3, "sec_den": 20}
        self.assertTrue(valid_packages([{"name": "one", "buys": [buy]}], {"A"}))
        for change in ({"spend": None}, {"ad_id": "invented"}, {"sec_num": 21}, {"sec_den": 0}):
            self.assertFalse(valid_packages([{"name": "one", "buys": [dict(buy, **change)]}], {"A"}), change)
        self.assertFalse(valid_packages([{"name": "one", "buys": []}], {"A"}))


if __name__ == "__main__":
    unittest.main()
