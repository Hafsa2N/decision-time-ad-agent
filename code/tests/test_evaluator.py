"""Corrupt good plans on purpose and confirm the evaluator rejects each one. Uses the official worked plans."""
import csv, importlib.util, json, os, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("judge_main", os.path.join(ROOT, "code", "evaluation", "main.py"))
E = importlib.util.module_from_spec(spec); spec.loader.exec_module(E)
DATA = os.path.join(ROOT, "dataset")
RAW = E.Raw(DATA)
REQ = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(DATA, "sample_marketing_requests.csv"), encoding="utf-8"))}
OUT = [r for r in csv.DictReader(open(os.path.join(DATA, "sample_output.csv"), encoding="utf-8"))]


class Corruption(unittest.TestCase):
    def each(self, change, text):
        """Apply a corruption wherever it is possible; every corrupted plan must FAIL for the right reason."""
        tried = 0
        for row in OUT:
            bad = dict(row)
            if change(bad, REQ[row["case_id"]]) is False:
                continue
            tried += 1
            verdict, why, _ = E.judge(REQ[row["case_id"]], bad, RAW, [])
            self.assertEqual(verdict, "FAIL", row["case_id"])
            self.assertTrue(any(text in w for w in why), (row["case_id"], why))
        self.assertGreater(tried, 5)

    def edit(self, row, col, fn):
        v = json.loads(row[col])
        if not v or fn(v) is False:
            return False
        row[col] = json.dumps(v)

    def test_official_plans_do_not_fail(self):
        self.assertFalse([r["case_id"] for r in OUT if E.judge(REQ[r["case_id"]], r, RAW, [])[0] == "FAIL"])

    def test_overspend(self):
        self.each(lambda r, q: self.edit(r, "allocations_json", lambda v: v[0].update(allocation_usd=v[0]["allocation_usd"] + 500)), "")

    def test_budget_does_not_reconcile(self):
        self.each(lambda r, q: r.update(unallocated_budget_usd=str(float(r["unallocated_budget_usd"]) + 1)), "do not equal")

    def test_wrong_metric(self):
        def up(v):
            if v[0]["primary"]["value"] is None:
                return False
            v[0]["primary"]["value"] += 1
        self.each(lambda r, q: self.edit(r, "decision_metrics_json", up), "metric values differ")

    def test_foreign_citation(self):
        self.each(lambda r, q: self.edit(r, "evidence_refs_json", lambda v: v.append({"source_id": "outcome-report_999999", "detail": "x"})), "outside this request")

    def test_ineligible_scope(self):
        def move(r, q):
            s = RAW.q("SELECT scope_id FROM case_scopes WHERE case_id=? AND eligible=0", q["case_id"])
            return self.edit(r, "allocations_json", lambda v: v[0]["scope"].update(scope_id=s[0][0])) if s else False
        self.each(move, "not eligible")

    def test_invalid_json(self):
        self.each(lambda r, q: r.update(allocations_json="{"), "does not parse")


if __name__ == "__main__":
    unittest.main()
