import copy
import csv
from io import StringIO
import unittest

from fastapi.testclient import TestClient

from app import app, load_alert_sample
from triage import evaluate

class AlertTriageTests(unittest.TestCase):
    def setUp(self):
        self.data = load_alert_sample()

    def test_sample_metrics_and_evidence(self):
        result = evaluate(self.data)
        self.assertEqual(result["metrics"], {
            "优先处置": 1, "待研判": 1, "已核对维护": 1, "复验通过": 1, "重复上报": 1,
        })
        self.assertEqual(result["rows"][0]["事件数"], 2)
        self.assertIn("多个来源", result["rows"][0]["研判证据"])
        self.assertIn("LOG-821", result["rows"][3]["研判证据"])

    def test_input_order_is_stable(self):
        expected = evaluate(self.data)
        self.data["alerts"].reverse()
        self.assertEqual(evaluate(self.data), expected)

    def test_conflicting_duplicate_is_rejected(self):
        self.data["alerts"][-1]["level"] = "high"
        with self.assertRaisesRegex(ValueError, "冲突"):
            evaluate(self.data)

    def test_full_window_is_half_open(self):
        self.data["alerts"].append({
            **self.data["alerts"][0], "id": "EV-103", "at": "2026-11-30T09:10:00+08:00",
        })
        rows = evaluate(self.data)["rows"]
        self.assertEqual([row["事件数"] for row in rows if row["资产"] == "order-api"], [2, 1])

    def test_maintenance_requires_matching_sources_and_executed_ticket(self):
        change = self.data["maintenance"][0]
        for edits in ({"performed": False}, {"expected_sources": ["other"]}, {"approved": False}):
            with self.subTest(edits=edits):
                updated = copy.deepcopy(self.data)
                updated["maintenance"] = [dict(change, **edits)]
                self.assertEqual(evaluate(updated)["rows"][1]["状态"], "待研判")

    def test_high_alert_cannot_be_explained_by_maintenance(self):
        self.data["alerts"][2]["level"] = "high"
        self.assertEqual(evaluate(self.data)["rows"][1]["状态"], "优先处置")

    def test_partial_or_invalid_retest_stays_open(self):
        self.assertIn("复验时间", evaluate(self.data)["rows"][2]["研判证据"])
        recovery = self.data["retests"]["EV-401"]
        recovery["checks"]["sources_green"]["app-metrics"] = False
        self.assertEqual(evaluate(self.data)["rows"][3]["状态"], "优先处置")
        recovery["checks"]["sources_green"]["app-metrics"] = True
        recovery["evidence"] = ""
        self.assertEqual(evaluate(self.data)["rows"][3]["状态"], "优先处置")

    def test_zero_alerts_and_csv_headers(self):
        self.data.update(alerts=[], retests={})
        with TestClient(app) as client:
            response = client.post("/alerts/api/report", json=self.data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(csv.reader(StringIO(response.text.removeprefix("\ufeff"))))[0][0], "首个事件")

    def test_alerts_routes_and_base_routes_both_work(self):
        with TestClient(app) as client:
            self.assertIn("安全告警研判", client.get("/alerts").text)
            sample = client.get("/alerts/api/sample").json()
            self.assertEqual(client.post("/alerts/api/evaluate", json=sample).json()["metrics"]["优先处置"], 1)
            self.assertEqual(client.post("/alerts/api/evaluate", json={}).status_code, 422)
            self.assertEqual(client.post("/api/evaluate", json=client.get("/api/sample").json()).status_code, 200)

if __name__ == "__main__":
    unittest.main(verbosity=2)
