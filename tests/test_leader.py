"""複数インスタンス（k8s の 2 replicas）で裏方の処理を1つに絞る仕組みのテスト。"""

import fcntl
import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class LeaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_lock = baton.LEADER_LOCK_FILE
        baton.LEADER_LOCK_FILE = Path(self.tmp.name) / "leader.lock"
        self.reset()

    def tearDown(self):
        self.release()
        baton.LEADER_LOCK_FILE = self.orig_lock
        self.tmp.cleanup()

    def reset(self):
        """このプロセスが持っているリーダー状態を捨てる（別インスタンスを模す）。"""
        self.release()
        baton._LEADER.update(handle=None, local=False, since=0.0)

    def release(self):
        handle = baton._LEADER.get("handle")
        if handle is not None and handle is not True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            handle.close()
        baton._LEADER.update(handle=None, local=False, since=0.0)

    def test_first_becomes_leader(self):
        self.assertTrue(baton.become_leader())
        self.assertTrue(baton.is_leader())
        # 2回目はロックを取り直さず True。
        self.assertTrue(baton.become_leader())

    def test_second_is_follower(self):
        # 別インスタンスがロックを持っている状態を作る。
        other = os.open(baton.LEADER_LOCK_FILE, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertFalse(baton.become_leader())
            self.assertFalse(baton.is_leader())
        finally:
            os.close(other)
        # 相手が消えれば取れる。
        self.assertTrue(baton.become_leader())

    def test_takeover_after_leader_released(self):
        self.assertTrue(baton.become_leader())
        self.release()
        # 前のリーダーが消えたら、待っていた側が次の周期で取れる。
        self.assertTrue(baton.become_leader())
        self.assertTrue(baton.is_leader())

    def test_unwritable_lock_treated_as_single_instance(self):
        # state が読めない環境では、従来どおり自分が担当する（止まらない）。
        baton.LEADER_LOCK_FILE = Path(self.tmp.name) / "no-such-dir" / "x" / "leader.lock"
        os.chmod(self.tmp.name, 0o500)
        try:
            self.assertTrue(baton.become_leader())
            self.assertTrue(baton.is_leader())
        finally:
            os.chmod(self.tmp.name, 0o700)


class AutoUpdateTest(unittest.TestCase):
    def setUp(self):
        self.orig = os.environ.pop("BATON_AUTO_UPDATE", None)

    def tearDown(self):
        os.environ.pop("BATON_AUTO_UPDATE", None)
        if self.orig is not None:
            os.environ["BATON_AUTO_UPDATE"] = self.orig

    def test_config_default(self):
        self.assertTrue(baton.auto_update_enabled({}))
        self.assertFalse(baton.auto_update_enabled({"auto_update": False}))

    def test_env_overrides_config(self):
        os.environ["BATON_AUTO_UPDATE"] = "0"
        self.assertFalse(baton.auto_update_enabled({"auto_update": True}))
        os.environ["BATON_AUTO_UPDATE"] = "false"
        self.assertFalse(baton.auto_update_enabled({}))
        os.environ["BATON_AUTO_UPDATE"] = "1"
        self.assertTrue(baton.auto_update_enabled({"auto_update": False}))

    def test_empty_env_is_ignored(self):
        os.environ["BATON_AUTO_UPDATE"] = ""
        self.assertTrue(baton.auto_update_enabled({}))


if __name__ == "__main__":
    unittest.main()
