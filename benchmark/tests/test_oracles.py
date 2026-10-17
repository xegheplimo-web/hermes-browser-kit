"""Oracles read observed context only — never the actor's claim."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from benchmark import oracles  # noqa: E402


def ctx(**kw):
    base = {"state": {"records": [], "uploads": [], "seed": 1},
            "url": "http://127.0.0.1:8811/forms",
            "page_text": "",
            "files": [],
            "elements": {}}
    base.update(kw)
    return base


class OracleTest(unittest.TestCase):
    def test_records_contains(self):
        c = ctx(state={"records": [{"id": "r7", "title": "Invoice",
                                    "amount": 42, "status": "active"}]})
        ok = oracles.evaluate({"kind": "state_records_contains",
                               "record": {"title": "Invoice", "amount": 42}}, c)
        self.assertTrue(ok["passed"])
        bad = oracles.evaluate({"kind": "state_records_contains",
                                "record": {"title": "Invoice", "amount": "42"}}, c)
        self.assertFalse(bad["passed"])

    def test_records_count(self):
        c = ctx(state={"records": [{"id": "r1"}, {"id": "r2"}]})
        self.assertTrue(oracles.evaluate({"kind": "state_records_count", "count": 2}, c)["passed"])
        self.assertFalse(oracles.evaluate({"kind": "state_records_count", "count": 3}, c)["passed"])

    def test_url_matches(self):
        c = ctx(url="http://127.0.0.1:8811/forms")
        self.assertTrue(oracles.evaluate({"kind": "url_matches", "pattern": "/forms$"}, c)["passed"])
        self.assertFalse(oracles.evaluate({"kind": "url_matches", "pattern": "/dynamic$"}, c)["passed"])

    def test_file_and_upload(self):
        c = ctx(files=["/tmp/report.csv"], state={"uploads": [{"name": "upload.txt"}]})
        self.assertTrue(oracles.evaluate({"kind": "file_downloaded", "name": "report.csv"}, c)["passed"])
        self.assertTrue(oracles.evaluate({"kind": "upload_recorded", "name": "upload.txt"}, c)["passed"])
        self.assertFalse(oracles.evaluate({"kind": "upload_recorded", "name": "other.txt"}, c)["passed"])

    def test_page_text(self):
        c = ctx(page_text="EV|canvas|ok")
        self.assertTrue(oracles.evaluate({"kind": "page_text_contains", "text": "EV|canvas|ok"}, c)["passed"])
        self.assertFalse(oracles.evaluate({"kind": "page_text_contains", "text": "EV|canvas|miss"}, c)["passed"])

    def test_element_visible_uses_key(self):
        target = {"css": "#delayed-panel"}
        key = '{"css": "#delayed-panel"}'
        c = ctx(elements={key: {"visible": True}})
        self.assertTrue(oracles.evaluate({"kind": "element_visible", "target": target}, c)["passed"])
        c["elements"][key] = {"visible": False}
        self.assertFalse(oracles.evaluate({"kind": "element_visible", "target": target}, c)["passed"])

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            oracles.evaluate({"kind": "nope"}, ctx())


if __name__ == "__main__":
    unittest.main()
