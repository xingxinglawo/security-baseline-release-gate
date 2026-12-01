from copy import deepcopy
import unittest
from app import load_sample
from engine import evaluate
from fastapi.testclient import TestClient
from app import app

class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.data = load_sample()

    def test_sample(self):
        result = evaluate(self.data)
        self.assertEqual(result["metrics"], {"通过": 1, "阻断": 2, "临时例外": 1})

    def test_repair_and_release(self):
        for row in self.data["evidence"].values():
            row.update(digest=self.data["release_digest"], passed=True)
        self.assertEqual(evaluate(self.data)["decision"], "允许发布")

    def test_critical_control_cannot_be_waived(self):
        self.data["exceptions"]["BASE-02"] = deepcopy(self.data["exceptions"]["BASE-03"])
        self.assertEqual(evaluate(self.data)["rows"][1]["状态"], "阻断")

    def test_expired_exception(self):
        self.data["exceptions"]["BASE-03"]["expires_at"] = self.data["as_of"]
        self.assertEqual(evaluate(self.data)["rows"][2]["状态"], "阻断")

    def test_self_approval_rejected(self):
        waiver = self.data["exceptions"]["BASE-03"]
        waiver["requested_by"] = waiver["reviewer"]
        self.assertEqual(evaluate(self.data)["rows"][2]["状态"], "阻断")

    def test_stale_or_missing_evidence_fails_closed(self):
        self.data["evidence"]["BASE-01"]["observed_at"] = "2026-11-28T01:00:00+08:00"
        del self.data["evidence"]["BASE-03"]
        self.assertEqual(evaluate(self.data)["metrics"]["阻断"], 4)

    def test_http_sample_and_validation(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.post("/api/evaluate", json=client.get("/api/sample").json()).status_code, 200)
            self.data["release_digest"] = "invalid"
            self.assertEqual(client.post("/api/evaluate", json=self.data).status_code, 422)

    def test_csv_neutralizes_cell_formulas(self):
        self.data["controls"][0]["name"] = "=1+1"
        with TestClient(app) as client:
            response = client.post("/api/report", json=self.data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("'=1+1", response.text)
        self.assertIn("attachment", response.headers["Content-Disposition"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
