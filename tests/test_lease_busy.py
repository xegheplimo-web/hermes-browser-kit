"""Regression tests for conservative lease liveness and SQLite contention."""
import ctypes
import importlib.util
import os
import sqlite3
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


if __name__ == "__main__":
    unittest.main()
