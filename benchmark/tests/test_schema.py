"""tasks.json must satisfy the frozen INTERFACES 5.2 contract."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from benchmark import schema_check  # noqa: E402


class SchemaTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "benchmark", "tasks.json"), encoding="utf-8") as f:
            self.doc = json.load(f)

    def test_tasks_valid(self):
        problems = schema_check.validate(self.doc)
        self.assertEqual([], problems)

    def test_groups_and_ids(self):
        ids = [t["id"] for t in self.doc["tasks"]]
        self.assertEqual(24, len(ids))
        self.assertEqual(24, len(set(ids)))
        groups = {}
        for t in self.doc["tasks"]:
            groups[t["group"]] = groups.get(t["group"], 0) + 1
        self.assertEqual({"dom_form": 4, "dynamic": 4, "frame_shadow": 4,
                          "browser_ops": 4, "visual": 4, "concurrency": 4}, groups)

    def test_inject_only_on_concurrency(self):
        for t in self.doc["tasks"]:
            if t.get("inject"):
                self.assertEqual("concurrency", t["group"])
                self.assertEqual("tab_steal", t["inject"]["op"])

    def test_every_task_has_oracle_and_actor(self):
        for t in self.doc["tasks"]:
            self.assertTrue(t["actor"], t["id"])
            self.assertIn(t["oracle"]["kind"], schema_check.ORACLE_KINDS, t["id"])


if __name__ == "__main__":
    unittest.main()
