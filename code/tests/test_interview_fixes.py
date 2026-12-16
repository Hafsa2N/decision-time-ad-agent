"""Regression tests for the gaps found in the post-submission interview.

1. Provenance: an extracted number must be cited from the words that state it, with the right unit.
2. A long code-written rationale must not drop a valid model-written test.
3. Writer batches: a reply that cannot be read is retried smaller; a missing requested deliverable is asked for once more.
All offline; no model calls.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from agent import canonical_ids, cite_check, cited  # noqa: E402
from llm import ModelUnavailable  # noqa: E402
from main import missing_deliverables, repair, write_group  # noqa: E402

SOURCE = "The signed test quote is $4,000 for 3 weeks per arm. Review after 14 days. Each arm needs at least 400 installs."


class Provenance(unittest.TestCase):
    def test_swapped_numbers_are_caught(self):
        # The interview case: both numbers exist in the text, but each is attached to the wrong field.
        self.assertIsNotNone(cited(3, "money", "$4,000 for 3 weeks per arm", SOURCE))
        self.assertIsNotNone(cited(4000, "days", "$4,000 for 3 weeks per arm", SOURCE))
        self.assertIsNone(cited(4000, "money", "$4,000 for 3 weeks per arm", SOURCE))
        self.assertIsNone(cited(14, "days", "Review after 14 days.", SOURCE))

    def test_quote_must_be_verbatim_source_text(self):
        self.assertEqual(cited(4000, "money", "quote is $4,000 per arm, signed", SOURCE), "quote is not in the source")
        self.assertEqual(cited(4000, "money", None, SOURCE), "no quote")

    def test_number_split_across_sentences_uses_snippets(self):
        # Price and review window in different sentences: a list of exact snippets is accepted.
        quote = ["$4,000 for 3 weeks per arm", "Review after 14 days"]
        self.assertIsNone(cited(14, "days", quote, SOURCE))

    def test_word_numbers_keep_their_unit(self):
        src = "Allow two days after delivery for reports."
        self.assertIsNone(cited(2, "days", "Allow two days after delivery", src))
        self.assertIsNotNone(cited(2, "money", "Allow two days after delivery", src))
        self.assertIsNone(cited(2, "days", "two more days after delivery", "Allow two more days after delivery."))

    def test_counts_are_not_money(self):
        self.assertIsNone(cited(400, "count", "Each arm needs at least 400 installs", SOURCE))
        self.assertIsNotNone(cited(4000, "count", "$4,000 for 3 weeks per arm", SOURCE))

    def test_whole_test_is_held_when_one_field_is_misattached(self):
        terms = {"test": {"media_per_arm_usd": 4000, "review_days": 3, "setup_fee_usd": 0, "min_per_arm": 400,
                          "quotes": {"media_per_arm_usd": "$4,000 for 3 weeks per arm", "review_days": "$4,000 for 3 weeks per arm",
                                     "min_per_arm": "Each arm needs at least 400 installs"}}}
        kept, rejected = cite_check(terms, SOURCE)
        self.assertIsNone(kept["test"])
        self.assertEqual([r["field"] for r in rejected], ["review_days"])

    def test_cited_test_is_kept_without_quotes(self):
        terms = {"test": {"media_per_arm_usd": 4000, "review_days": 14, "setup_fee_usd": 0,
                          "quotes": {"media_per_arm_usd": "$4,000 for 3 weeks per arm", "review_days": "Review after 14 days."}}}
        kept, rejected = cite_check(terms, SOURCE)
        self.assertEqual(rejected, [])
        self.assertEqual(kept["test"], {"media_per_arm_usd": 4000, "review_days": 14, "setup_fee_usd": 0})

    def test_per_arm_field_needs_per_arm_words(self):
        terms = {"test": {"media_per_arm_usd": 4000, "quotes": {"media_per_arm_usd": "$4,000 for 3 weeks"}}}
        kept, rejected = cite_check(terms, SOURCE)
        self.assertIsNone(kept["test"])
        self.assertIn("per arm", rejected[0]["reason"])

    def test_package_buy_must_cite_its_own_ad(self):
        src = "Option A books ad_03 in Leeds for $500 with 12 orders and 1 return from 30. Option B books ad_07 in York for $300 with 9 orders and 2 returns from 20."
        good = {"fixed_options": [{"name": "A", "buys": [{"ad_id": "ad_03", "region": "Leeds", "spend": 500, "outcomes": 12, "sec_num": 1, "sec_den": 30,
                                                          "quote": "ad_03 in Leeds for $500 with 12 orders and 1 return from 30"}]}]}
        kept, rejected = cite_check(good, src)
        self.assertEqual(rejected, [])
        self.assertNotIn("quote", kept["fixed_options"][0]["buys"][0])
        # Same numbers, but attached to ad_07: the quote is about ad_03.
        bad = {"fixed_options": [{"name": "A", "buys": [dict(good["fixed_options"][0]["buys"][0], ad_id="ad_07")]}]}
        kept, rejected = cite_check(bad, src)
        self.assertIsNone(kept["fixed_options"])
        self.assertEqual(rejected[-1]["reason"], "quote does not name this ad")

    def test_per_market_limit_needs_percent(self):
        kept, rejected = cite_check({"per_market_limit_pct": 8, "per_market_limit_quote": "no market above 8% returns"}, "Keep no market above 8% returns.")
        self.assertEqual((kept["per_market_limit_pct"], rejected), (8, []))
        kept, rejected = cite_check({"per_market_limit_pct": 8, "per_market_limit_quote": "8 markets"}, "Across 8 markets.")
        self.assertIsNone(kept["per_market_limit_pct"])


class AdNames(unittest.TestCase):
    def test_plain_word_ad_names_become_evidence_ids(self):
        plan = {"rationale": "Ad 147 beat ad 21 on cost.", "proposed_tests": [{"arms": ["Ad 147 control", "Ad 999 idea"]}]}
        got = canonical_ids(plan, {"ad_147", "ad_21"})
        self.assertEqual(got["rationale"], "ad_147 beat ad_21 on cost.")
        # An ad that is not in the case stays as written, so the verifier still catches it.
        self.assertEqual(got["proposed_tests"][0]["arms"], ["ad_147 control", "Ad 999 idea"])
        self.assertIsNone(canonical_ids(None, {"ad_1"}))


class FakeAgent:
    """Stands in for Agent.write: scripted replies, records each call."""
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def write(self, group, feedback=None):
        self.calls.append(([s["packet"]["case_id"] for s in group], feedback))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        for s in group:
            s["writer_response_status"] = "complete"
        return {s["packet"]["case_id"]: r(s) for s in group}, {}


def state(cid, test=True):
    return {"packet": {"case_id": cid}, "trace": [], "expected_deliverables": {"test_proposal": test, "creative_recommendation": False}}


class Writer(unittest.TestCase):
    def test_unreadable_reply_is_retried_as_two_halves(self):
        plan = lambda s: {"rationale": "ok", "proposed_tests": [{}], "creative_recommendations": []}
        agent, drafts, log = FakeAgent([ValueError("bad json"), plan, plan]), {}, []
        write_group(agent, [state("case_1"), state("case_2"), state("case_3")], drafts, log)
        self.assertEqual([c[0] for c in agent.calls], [["case_1", "case_2", "case_3"], ["case_1"], ["case_2", "case_3"]])
        self.assertEqual(sorted(drafts), ["case_1", "case_2", "case_3"])

    def test_quota_stop_is_not_retried(self):
        agent, drafts, log = FakeAgent([ModelUnavailable("plan limit reached")]), {}, []
        group = [state("case_1"), state("case_2")]
        write_group(agent, group, drafts, log)
        self.assertEqual(len(agent.calls), 1)
        self.assertEqual({s["writer_response_status"] for s in group}, {"request_failed"})

    def test_missing_test_is_asked_for_once_and_kept_only_if_complete(self):
        a, b = state("case_1"), state("case_2")
        a["writer_response_status"] = b["writer_response_status"] = "partial"
        drafts = {"case_1": {"proposed_tests": []}, "case_2": {"proposed_tests": []}}
        fixed = lambda s: {"proposed_tests": [{"arms": ["A", "B"]}]} if s["packet"]["case_id"] == "case_1" else {"proposed_tests": []}
        agent, log = FakeAgent([fixed]), []
        self.assertEqual(repair(agent, [a, b], drafts, log, 8), 2)
        self.assertEqual(len(agent.calls), 1)
        self.assertIn("test proposal", agent.calls[0][1]["case_1"][0])
        self.assertEqual(drafts["case_1"]["proposed_tests"], [{"arms": ["A", "B"]}])
        self.assertEqual(b["writer_response_status"], "partial")
        self.assertEqual(b["trace"][-1]["result"], "still missing")

    def test_nothing_to_repair_when_complete_or_not_asked(self):
        self.assertEqual(missing_deliverables(state("case_1", test=False), {}), [])
        self.assertEqual(missing_deliverables(state("case_1"), {"proposed_tests": [{}]}), [])


if __name__ == "__main__":
    unittest.main()
