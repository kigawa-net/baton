"""asset_put は、MariaDB のデッドロック(1213)を再試行で乗り越える。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_aput", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_aput", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class FakeCursor:
    def __init__(self, fail_times, code):
        self.calls = 0
        self.fail_times = fail_times
        self.code = code

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise Exception(self.code, "Deadlock found")


class FakeConn:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur


class AssetPutRetryTest(unittest.TestCase):
    def run_put(self, fail_times, code):
        cur = FakeCursor(fail_times, code)
        with mock.patch.object(baton, "_db_begin", return_value=FakeConn(cur)), \
             mock.patch.object(baton.time, "sleep"):
            baton.asset_put("x", b"y")
        return cur.calls

    def test_retries_deadlock(self):
        self.assertEqual(self.run_put(2, 1213), 3)

    def test_gives_up_after_four(self):
        with self.assertRaises(Exception):
            self.run_put(10, 1213)

    def test_other_errors_not_retried(self):
        with self.assertRaises(Exception):
            self.run_put(1, 1045)


if __name__ == "__main__":
    unittest.main()
