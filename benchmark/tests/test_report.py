"""Report: paired delta, bootstrap CI, missing-task listing."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from benchmark import report  # noqa: E402


def write_rows(directory, rows):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "rows.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def row(task_id, success, duration, config="cfg", run=0, group="dom_form"):
    return {"task_id": task_id, "group": group, "config": config, "run": run,
            "success": success, "silent_failure": False, "error_class": None,
            "duration_s": duration, "action_count": 3, "retries": 0,
            "oracle_detail": "", "ts": "2026-10-17T00:00:00+0700"}


class ReportTest(unittest.TestCase):
    def test_summary_and_percentiles(self):
        with tempfile.TemporaryDirectory() as d:
            write_rows(d, [row("df-01", True, 1.0), row("df-01", True, 3.0),
                           row("df-02", False, 2.0)])
            rows = report.load_rows(d)
            s = report.summarize(rows)
            self.assertEqual(3, s["runs"])
            self.assertEqual(2, s["success"])
            self.assertAlmostEqual(2 / 3, s["success_rate"], places=4)
            self.assertEqual(2.0, s["p50_s"])
            self.assertIsNotNone(s["p95_s"])

    def test_paired_delta_and_ci(self):
        with tempfile.TemporaryDirectory() as base, tempfile.TemporaryDirectory() as cand:
            write_rows(base, [row("df-01", False, 2.0), row("df-02", False, 2.0),
                              row("df-09", True, 1.0)])
            write_rows(cand, [row("df-01", True, 1.0), row("df-02", True, 1.0),
                              row("df-10", True, 1.0)])
            pair = report.paired_delta(report.load_rows(base), report.load_rows(cand))
            self.assertEqual(2, pair["paired_tasks"])
            self.assertEqual(["df-09"], pair["only_in_baseline"])
            self.assertEqual(["df-10"], pair["only_in_candidate"])
            self.assertAlmostEqual(1.0, pair["success_rate_delta_mean"], places=4)
            lo, hi = pair["success_rate_delta_ci95"]
            self.assertLessEqual(lo, hi)

    def test_cli_writes_summary_and_markdown(self):
        with tempfile.TemporaryDirectory() as d:
            write_rows(d, [row("df-01", True, 1.5), row("df-02", True, 2.5)])
            code = report.main([d])
            self.assertEqual(0, code)
            with open(os.path.join(d, "summary.json"), encoding="utf-8") as f:
                doc = json.load(f)
            self.assertEqual(2, doc["summary"]["runs"])
            with open(os.path.join(d, "report.md"), encoding="utf-8") as f:
                self.assertIn("Benchmark report", f.read())

    def test_missing_metrics_are_null_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            write_rows(d, [])
            rows = report.load_rows(d)
            s = report.summarize(rows)
            self.assertIsNone(s["p50_s"])
            self.assertIsNone(s["success_rate"])


if __name__ == "__main__":
    unittest.main()
