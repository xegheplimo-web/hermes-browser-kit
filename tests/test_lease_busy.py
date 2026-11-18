"""Regression tests for conservative lease liveness and SQLite contention."""
import ctypes
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from unittest import mock


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEASE_PATH = os.path.join(REPO, "kit", "bhkit", "lease.py")
SPEC = importlib.util.spec_from_file_location("lease_under_test", LEASE_PATH)
lease = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lease)


class LeaseBusyTests(unittest.TestCase):
    def _locked_connection(self, message="database is locked"):
        con = mock.Mock()
        con.execute.side_effect = sqlite3.OperationalError(message)
        return con

    def test_current_pid_is_alive(self):
        self.assertTrue(lease._pid_alive(os.getpid()))

    def test_invalid_pid_is_dead(self):
        self.assertFalse(lease._pid_alive(0x7FFFFFFF))

    @unittest.skipUnless(os.name == "nt", "Windows-only GetLastError behavior")
    def test_access_denied_means_alive(self):
        kernel32 = ctypes.windll.kernel32
        with mock.patch.object(kernel32, "OpenProcess", return_value=0), \
                mock.patch.object(kernel32, "GetLastError", return_value=5):
            self.assertTrue(lease._pid_alive(1234))

    @unittest.skipUnless(os.name == "nt", "Windows-only GetLastError behavior")
    def test_other_open_process_error_means_dead(self):
        kernel32 = ctypes.windll.kernel32
        with mock.patch.object(kernel32, "OpenProcess", return_value=0), \
                mock.patch.object(kernel32, "GetLastError", return_value=87):
            self.assertFalse(lease._pid_alive(1234))

    def test_acquire_once_reports_busy(self):
        con = self._locked_connection()
        with mock.patch.object(lease, "_connect", return_value=con):
            self.assertEqual(
                lease._acquire_once("instance", "target", "run", 15),
                {"ok": False, "outcome": "LEASE_BUSY"},
            )

    def test_renew_reports_busy(self):
        con = self._locked_connection()
        with mock.patch.object(lease, "_connect", return_value=con):
            self.assertEqual(
                lease.lease_renew(1),
                {"ok": False, "outcome": "LEASE_BUSY"},
            )

    def test_release_reports_busy(self):
        con = self._locked_connection()
        with mock.patch.object(lease, "_connect", return_value=con):
            self.assertEqual(
                lease.lease_release(1),
                {"ok": False, "outcome": "LEASE_BUSY"},
            )

    def test_non_lock_operational_error_still_raises(self):
        con = self._locked_connection("no such table")
        with mock.patch.object(lease, "_connect", return_value=con):
            with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
                lease._acquire_once("instance", "target", "run", 15)


class ReleaseInUsePathTests(unittest.TestCase):
    r"""release_in_use must find a live registry row under ANY spelling of
    the same directory — ``..`` segments, case, ``\\?\`` prefix, and on
    Windows 8.3 short names (T-263: an invisible live row lets GC delete a
    release a live pid still holds)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._old_db = os.environ.get("BH_LEASE_DB")
        os.environ["BH_LEASE_DB"] = os.path.join(
            self._tmp.name, "lease.sqlite")

        def _restore():
            if self._old_db is None:
                os.environ.pop("BH_LEASE_DB", None)
            else:
                os.environ["BH_LEASE_DB"] = self._old_db
        self.addCleanup(_restore)

    def _register_live(self, release_dir):
        lease.registry_register(
            version="9.9.9-test", release_dir=release_dir, pid=os.getpid())

    def test_equivalent_spellings_find_live_row(self):
        rel = os.path.join(self._tmp.name, "release-0.5.0")
        os.makedirs(rel)
        self._register_live(rel)
        spellings = [
            os.path.join(rel, os.pardir, os.path.basename(rel)),
            rel + os.sep + ".",
        ]
        if os.name == "nt":
            spellings.append(os.path.join(
                os.path.dirname(rel),
                os.path.basename(rel).swapcase()))
            spellings.append("\\\\?\\" + os.path.abspath(rel))
        for spelling in spellings:
            with self.subTest(spelling=spelling):
                res = lease.release_in_use(spelling)
                self.assertTrue(res["in_use"], res)
                self.assertIn(os.getpid(), res["pids"])

    def test_different_directory_is_not_matched(self):
        rel1 = os.path.join(self._tmp.name, "release-a")
        rel2 = os.path.join(self._tmp.name, "release-b")
        os.makedirs(rel1)
        os.makedirs(rel2)
        self._register_live(rel1)
        res = lease.release_in_use(rel2)
        self.assertFalse(res["in_use"], res)
        self.assertEqual(res["pids"], [])

    @unittest.skipUnless(os.name == "nt",
                         "8.3 short names are Windows-only")
    def test_short_name_spelling_finds_live_row(self):
        kernel32 = ctypes.windll.kernel32
        long_dir = os.path.join(
            self._tmp.name, "release-with-a-rather-long-name-0.5.0")
        os.makedirs(long_dir)
        buf = ctypes.create_unicode_buffer(32767)
        n = kernel32.GetShortPathNameW(long_dir, buf, len(buf))
        if not n or buf.value == long_dir:
            self.skipTest("volume has 8.3 short names disabled")
        short_dir = buf.value
        self.assertNotEqual(
            os.path.normcase(short_dir), os.path.normcase(long_dir))
        self._register_live(long_dir)
        res = lease.release_in_use(short_dir)
        self.assertTrue(res["in_use"], res)
        self.assertIn(os.getpid(), res["pids"])


if __name__ == "__main__":
    unittest.main()
