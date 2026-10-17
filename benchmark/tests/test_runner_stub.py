"""Runner + stub driver against the REAL fixture server (no Chrome).

Starts tests/site/server.py on 8821/8822 for the duration of the module.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from benchmark import runner  # noqa: E402

BASE = "http://127.0.0.1:8821"
PARTNER = "http://127.0.0.1:8822"


def _alive(url):
    try:
        with urllib.request.urlopen(url, timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


class RunnerStubTest(unittest.TestCase):
    server = None

    @classmethod
    def setUpClass(cls):
        cls.server = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "tests", "site", "server.py"),
             "--port", "8821", "--partner-port", "8822"],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 15
        while time.time() < deadline:
            if _alive(BASE + "/__health") and _alive(PARTNER + "/partner.html"):
                return
            time.sleep(0.2)
        cls.tearDownClass()
        raise unittest.SkipTest("fixture server did not start on 8821/8822")

    @classmethod
    def tearDownClass(cls):
        if cls.server and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.server.kill()

    def _run(self, out, config="baseline", only="dom_form", runs=1):
        argv = ["--tasks", os.path.join(ROOT, "benchmark", "tasks.json"),
                "--config", config, "--runs", str(runs), "--driver", "stub",
                "--out", out, "--only", only, "--base", BASE, "--partner", PARTNER,
                "--allow-failures"]
        code = runner.main(argv)
        rows = []
        with open(os.path.join(out, "rows.jsonl"), encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rows.append(json.loads(line))
        return code, rows

    def test_dom_form_group_passes(self):
        with tempfile.TemporaryDirectory() as out:
            code, rows = self._run(out)
            self.assertEqual(0, code)
            self.assertEqual(4, len(rows))
            for row in rows:
                self.assertTrue(row["success"], row)
                self.assertFalse(row["silent_failure"], row)
                self.assertIsNone(row["error_class"], row)

    def test_silent_click_is_detected(self):
        with tempfile.TemporaryDirectory() as out:
            code, rows = self._run(out, config="baseline-faulty")
            self.assertEqual(0, code)
            self.assertEqual(4, len(rows))
            self.assertTrue(all(r["silent_failure"] for r in rows),
                            [r["task_id"] for r in rows if not r["silent_failure"]])
            self.assertTrue(all(not r["success"] for r in rows))

    def test_rows_are_jsonl_with_required_fields(self):
        with tempfile.TemporaryDirectory() as out:
            self._run(out, only="dy-04")
            with open(os.path.join(out, "rows.jsonl"), encoding="utf-8") as f:
                row = json.loads(f.readline())
        for key in ("task_id", "group", "config", "run", "success",
                    "silent_failure", "error_class", "duration_s",
                    "action_count", "retries", "oracle_detail", "ts"):
            self.assertIn(key, row)

    def test_dry_run_prints_plan(self):
        code = runner.main(["--dry-run", "--runs", "3"])
        self.assertEqual(0, code)


if __name__ == "__main__":
    unittest.main()
