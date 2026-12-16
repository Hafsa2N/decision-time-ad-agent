"""Focused, offline tests for the approved deterministic quality fixes."""
import csv
import importlib.util
import json
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "code"))
from agent import Agent, index_writer_response, secondary_metric_output
from main import ASK_TEST_PROPOSAL, COLUMNS, write_group

EVAL_PATH = os.path.join(ROOT, "code", "evaluation", "main.py")
SPEC = importlib.util.spec_from_file_location("quality_evaluator", EVAL_PATH)
E = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(E)
DATA = os.path.join(ROOT, "dataset")


class BoundedMetricTests(unittest.TestCase):
    def load_case_642(self):
        with open(os.path.join(DATA, "marketing_requests.csv"), encoding="utf-8", newline="") as fh:
            req = next(r for r in csv.DictReader(fh) if r["case_id"] == "case_642")
        with open(os.path.join(ROOT, "code", "tests", "fixtures", "case_642.json"), encoding="utf-8") as fh:
            row = json.load(fh)
        return req, row

    def test_serializer_keeps_measurement_pending_and_adds_bounds(self):
        metric = secondary_metric_output(
            {"secondary_rate": None, "secondary_status": "pending", "meets_limit": True,
             "secondary_bounds": [0.0, 2.0]},
            {"secondary_metric": "live_mode_misrouting_rate", "operator": "<=", "limit": 2.0},
        )
        self.assertIsNone(metric["value"])
        self.assertEqual(metric["status"], "pending")
        self.assertEqual(metric["bounds_pct"], {"best_case": 0.0, "worst_case": 2.0})
        self.assertNotIn("decision_basis", metric)
        self.assertIs(metric["meets_limit"], True)

    def test_serializer_omits_missing_malformed_or_reversed_bounds(self):
        for bounds in (None, [], [0, "bad"], [True, 2], [3, 2], [-1, 2], [0, 101]):
            candidate = {"secondary_rate": None, "secondary_status": "pending", "meets_limit": True}
            if bounds is not None:
                candidate["secondary_bounds"] = bounds
            metric = secondary_metric_output(candidate,
                {"secondary_metric": "metric", "operator": "<=", "limit": 2})
            self.assertIsNone(metric["value"])
            self.assertEqual(metric["status"], "pending")
            self.assertNotIn("bounds_pct", metric)
            if bounds is not None:
                self.assertIsNone(metric["meets_limit"])

    def test_serializer_uses_lower_bound_for_greater_than_or_equal(self):
        metric = secondary_metric_output(
            {"secondary_rate": None, "secondary_status": "pending", "meets_limit": True,
             "secondary_bounds": [7.9, 12.0]},
            {"secondary_metric": "metric", "operator": ">=", "limit": 8.0},
        )
        self.assertIsNone(metric["value"])
        self.assertEqual(metric["bounds_pct"], {"best_case": 7.9, "worst_case": 12.0})
        self.assertIs(metric["meets_limit"], False)

    def test_local_evaluator_accepts_correct_bounded_metric(self):
        req, row = self.load_case_642()
        metrics = json.loads(row["decision_metrics_json"])
        spanish = next(m for m in metrics if m["ad_variant_id"] == "ad_191")
        spanish["secondary"].update({"bounds_pct": {"best_case": 0.0, "worst_case": 2.0}})
        row["decision_metrics_json"] = json.dumps(metrics, separators=(",", ":"))
        raw = E.Raw(DATA)
        try:
            verdict, reasons, _ = E.judge(req, row, raw, [])
        finally:
            raw.db.close()
        self.assertNotIn("1 metric values differ from the raw tables", reasons)
        self.assertNotEqual(verdict, "FAIL")

    def test_local_evaluator_rejects_wrong_bound(self):
        req, row = self.load_case_642()
        metrics = json.loads(row["decision_metrics_json"])
        spanish = next(m for m in metrics if m["ad_variant_id"] == "ad_191")
        spanish["secondary"].update({"bounds_pct": {"best_case": 0.0, "worst_case": 2.5}})
        row["decision_metrics_json"] = json.dumps(metrics, separators=(",", ":"))
        raw = E.Raw(DATA)
        try:
            verdict, reasons, _ = E.judge(req, row, raw, [])
        finally:
            raw.db.close()
        self.assertEqual(verdict, "FAIL")
        self.assertIn("1 metric values differ from the raw tables", reasons)

    def test_missing_and_malformed_bounds_do_not_crash_evaluator(self):
        req, base = self.load_case_642()
        raw = E.Raw(DATA)
        try:
            for bounds in (None, "bad", {"best_case": "x", "worst_case": 2.0},
                           {"best_case": 3.0, "worst_case": 2.0}, {"best_case": 0.0},
                           {"best_case": float("nan"), "worst_case": 2.0}):
                row = dict(base)
                metrics = json.loads(row["decision_metrics_json"])
                spanish = next(m for m in metrics if m["ad_variant_id"] == "ad_191")
                if bounds is None:
                    spanish["secondary"].pop("bounds_pct", None)
                else:
                    spanish["secondary"]["bounds_pct"] = bounds
                row["decision_metrics_json"] = json.dumps(metrics, separators=(",", ":"))
                verdict, reasons, _ = E.judge(req, row, raw, [])
                self.assertEqual(verdict, "FAIL")
                self.assertIn("metric values differ", " ".join(reasons))
        finally:
            raw.db.close()

    def test_bounded_evaluator_uses_conservative_edge_for_both_operators(self):
        self.assertIs(E.conservative_bound_meets({"best_case": 0, "worst_case": 2}, "<=", 2), True)
        self.assertIs(E.conservative_bound_meets({"best_case": 0, "worst_case": 2.1}, "<=", 2), False)
        self.assertIs(E.conservative_bound_meets({"best_case": 8, "worst_case": 12}, ">=", 8), True)
        self.assertIs(E.conservative_bound_meets({"best_case": 7.9, "worst_case": 12}, ">=", 8), False)
        self.assertIsNone(E.conservative_bound_meets({"best_case": 9, "worst_case": 8}, ">=", 8))

    def test_output_header_remains_the_published_contract(self):
        self.assertEqual(COLUMNS, ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
                                   "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"])

    def test_test_proposal_intent_does_not_treat_test_mode_or_report_review_as_proposal(self):
        self.assertTrue(ASK_TEST_PROPOSAL.search("Design an A/B test of the opening line."))
        self.assertTrue(ASK_TEST_PROPOSAL.search("What A/B test would show whether the edit helps?"))
        self.assertFalse(ASK_TEST_PROPOSAL.search("Review the completed A/B test report."))
        self.assertFalse(ASK_TEST_PROPOSAL.search("first completed test-mode checkout"))


class WriterCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.states = [{"packet": {"case_id": "case_a"}}, {"packet": {"case_id": "case_b"}}]

    def plan(self, cid, creative=None, tests=None):
        return {"case_id": cid, "rationale": "Grounded summary.",
                "creative_recommendations": creative or [], "proposed_tests": tests or []}

    def test_requested_test_proposal_missing_is_partial(self):
        self.states[0]["asks"] = {"test_proposal": True}
        _, statuses, _ = index_writer_response(self.states, {"plans": [self.plan("case_a"), self.plan("case_b")]})
        self.assertEqual(statuses["case_a"], "partial")
        self.assertEqual(statuses["case_b"], "complete")

    def test_broad_legacy_test_mention_is_not_a_required_proposal(self):
        self.states[0]["asks"] = {"test_proposal": True}
        self.states[0]["expected_deliverables"] = {"test_proposal": False}
        _, statuses, _ = index_writer_response(self.states, {"plans": [self.plan("case_a"), self.plan("case_b")]})
        self.assertEqual(statuses["case_a"], "complete")

    def test_requested_creative_recommendation_missing_is_partial(self):
        self.states[0]["asks"] = {"creative_advice": True}
        _, statuses, _ = index_writer_response(self.states, {"plans": [self.plan("case_a"), self.plan("case_b")]})
        self.assertEqual(statuses["case_a"], "partial")

    def test_requested_new_creative_brief_missing_is_partial(self):
        self.states[0]["asks"] = {"new_creative_brief": True}
        _, statuses, _ = index_writer_response(self.states, {"plans": [self.plan("case_a"), self.plan("case_b")]})
        self.assertEqual(statuses["case_a"], "partial")

    def test_missing_case_response_is_partial_not_success(self):
        plans, statuses, _ = index_writer_response(self.states, {"plans": [self.plan("case_a")]})
        self.assertEqual(set(plans), {"case_a"})
        self.assertEqual(statuses, {"case_a": "complete", "case_b": "partial"})

    def test_invalid_and_duplicate_responses_are_invalid(self):
        duplicate = self.plan("case_b")
        _, statuses, _ = index_writer_response(self.states, {"plans": [
            {"case_id": "case_a", "rationale": "Missing required arrays."}, duplicate, duplicate]})
        self.assertEqual(statuses["case_a"], "invalid")
        self.assertEqual(statuses["case_b"], "invalid")
        _, invalid, _ = index_writer_response(self.states, {"plans": None})
        self.assertEqual(set(invalid.values()), {"invalid"})

    def test_writer_call_exception_is_request_failed(self):
        class FailingAgent:
            def write(self, group, feedback=None):
                raise RuntimeError("offline failure")
        drafts, log = {}, []
        write_group(FailingAgent(), self.states, drafts, log)
        self.assertEqual([s["writer_response_status"] for s in self.states], ["request_failed", "request_failed"])
        self.assertFalse(drafts)
        self.assertTrue(any("offline failure" in entry for entry in log))

    def test_unexpected_case_ids_are_recorded(self):
        _, statuses, diagnostics = index_writer_response(self.states, {"plans": [
            self.plan("case_a"), self.plan("case_b"), self.plan("case_extra")]})
        self.assertEqual(statuses, {"case_a": "complete", "case_b": "complete"})
        self.assertEqual(diagnostics["unexpected_case_ids"], ["case_extra"])

    def test_assemble_marks_dropped_requested_advice_partial(self):
        agent = Agent(store=None, model=None, studio=None)
        agent.fallback_rationale = lambda state: "Fallback rationale only."
        agent.verify_text = lambda state, plan, facts, **kw: (["synthetic rejection"]
            if "creative_recommendations" in plan or "comparisons" in plan else [])
        agent.analyzed = lambda state: []
        state = {"packet": {"limit": 10, "operator": "<=", "secondary_metric": "metric"},
                 "d": {}, "result": {}, "asks": {"creative_advice": True},
                 "writer_response_status": "complete", "trace": []}
        plan = {"rationale": "Supported summary.", "creative_recommendations": [
            {"element": "opening", "proposed_change": "Show the product earlier."}], "proposed_tests": []}
        facts = {"allocations": [], "ads": {"ad_1": {}}, "reference_extract": []}
        assembled = agent.assemble(state, plan, facts)
        record = state["trace"][-1]
        self.assertEqual(assembled["creative_recommendations"], [])
        self.assertEqual(record["response_status"], "partial")
        self.assertEqual(record["rationale_from"], "model")

    def test_assemble_marks_dropped_requested_test_partial(self):
        agent = Agent(store=None, model=None, studio=None)
        agent.fallback_rationale = lambda state: "Fallback rationale only."
        agent.verify_text = lambda state, plan, facts, **kw: (["synthetic rejection"] if "comparisons" in plan else [])
        agent.analyzed = lambda state: []
        state = {"packet": {"limit": 10, "operator": "<=", "secondary_metric": "metric"},
                 "d": {}, "result": {}, "asks": {"test_proposal": True},
                 "writer_response_status": "complete", "trace": []}
        plan = {"rationale": "Supported summary.", "creative_recommendations": [],
                "proposed_tests": [{"arms": ["A", "B"], "varied": ["opening"],
                                    "held_fixed": ["audience"], "decision_rule": "Switch if metric improves under 10."}]}
        facts = {"allocations": [], "ads": {}, "reference_extract": []}
        assembled = agent.assemble(state, plan, facts)
        self.assertFalse(any(c.get("status") == "proposed" for c in assembled["comparisons"]))
        self.assertEqual(state["trace"][-1]["response_status"], "partial")

    def test_fallback_rationale_does_not_complete_missing_deliverable(self):
        agent = Agent(store=None, model=None, studio=None)
        agent.fallback_rationale = lambda state: "Fallback rationale only."
        agent.analyzed = lambda state: []
        state = {"packet": {"limit": 10, "operator": "<=", "secondary_metric": "metric"},
                 "d": {}, "result": {}, "asks": {"test_proposal": True},
                 "writer_response_status": "partial", "trace": []}
        facts = {"allocations": [], "ads": {}, "reference_extract": []}
        assembled = agent.assemble(state, None, facts)
        self.assertEqual(assembled["rationale"], "Fallback rationale only.")
        self.assertEqual(assembled["comparisons"], [])
        self.assertEqual(state["trace"][-1]["response_status"], "partial")

    def test_request_failed_and_invalid_states_survive_fallback(self):
        agent = Agent(store=None, model=None, studio=None)
        agent.fallback_rationale = lambda state: "Fallback rationale only."
        agent.analyzed = lambda state: []
        facts = {"allocations": [], "ads": {}, "reference_extract": []}
        for status in ("request_failed", "invalid"):
            state = {"packet": {"limit": 10, "operator": "<=", "secondary_metric": "metric"},
                     "d": {}, "result": {}, "asks": {"test_proposal": True},
                     "writer_response_status": status, "trace": []}
            agent.assemble(state, None, facts)
            self.assertEqual(state["trace"][-1]["response_status"], status)

    def test_local_evaluator_surfaces_incomplete_writer_as_review(self):
        with open(os.path.join(DATA, "sample_marketing_requests.csv"), encoding="utf-8", newline="") as fh:
            request = next(csv.DictReader(fh))
        with open(os.path.join(DATA, "sample_output.csv"), encoding="utf-8", newline="") as fh:
            row = next(csv.DictReader(fh))
        raw = E.Raw(DATA)
        try:
            for writer_step, expected_reason in (
                    ({"step": "write_and_verify", "response_status": "partial", "dropped": []}, "writer response is partial"),
                    ({"step": "write_and_verify", "response_status": "complete", "unexpected_case_ids": ["case_extra"], "dropped": []}, "unexpected case IDs"),
                    ({"step": "write_and_verify", "response_status": "complete", "dropped": [{"piece": "creative"}]}, "dropped during validation")):
                verdict, reasons, _ = E.judge(request, row, raw, [writer_step])
                self.assertEqual(verdict, "REVIEW")
                self.assertTrue(any(expected_reason in reason for reason in reasons))
            required = {"step": "write_and_verify", "response_status": "complete",
                        "expected_deliverables": {"creative_recommendation": True, "test_proposal": True},
                        "dropped": []}
            row_missing = dict(row, creative_recommendations_json="[]", comparisons_json="[]")
            verdict, reasons, _ = E.judge(request, row_missing, raw, [required])
            self.assertEqual(verdict, "REVIEW")
            self.assertTrue(any("requested creative recommendation is missing" in r for r in reasons))
            self.assertTrue(any("requested test proposal is missing" in r for r in reasons))
        finally:
            raw.db.close()


if __name__ == "__main__":
    unittest.main()
