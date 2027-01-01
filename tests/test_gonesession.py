"""起動後に上流へ無かったセッション（gone）の扱い。

停止中 pod の古いセッションを開いて起動すると、上流が Session not found(404) を
返すことがある（実測: 2026-12-25 18:56、one-infra）。生の 404 を出して保存会話
まで消す代わりに、一覧・振り分けからは外しつつ保存会話を残して gone で見せる。
起動待ちの間も本文に生成中と同じバーを出す。
"""
import importlib.machinery
import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

loader = importlib.machinery.SourceFileLoader("baton_gone", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton._deprecated_models.clear()
baton._auth_avoid_until.clear()

SID = "ses_d5623ac99fferDeK7StNc1P1dk"
CACHED = {"messages": [{"id": "m1", "role": "assistant", "text": "保存した本文"}],
          "at": 1760000000.0}


def not_found():
    return baton.RelayError(
        f"OpenCode GET /api/session/{SID}/message?limit=200&order=desc が 404 を返しました: "
        f"Session not found: {SID}", 404)


class FetchGoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        baton.SESSION_BACKEND.clear()
        self.addCleanup(baton.SESSION_BACKEND.clear)
        baton._INDEX.update(key=None, loaded=False, map={})
        self.addCleanup(baton._INDEX.update, key=None, loaded=False, map={})
        baton._MESSAGE_FEED.update(on=False, request={}, fetch={}, tail={})
        self.config = Path(self.tmp.name) / "baton"
        self.config.mkdir()

    def patch(self, name, *args, **kwargs):
        p = mock.patch.object(baton, name, *args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_404_with_cache_keeps_messages_and_flags_gone(self):
        baton.SESSION_BACKEND[SID] = "b"
        baton._INDEX["map"][SID] = "b"
        self.patch("message_cache_disk_get", return_value=CACHED)
        self.patch("coldstart_asleep", return_value=False)
        self.patch("oc_request", side_effect=not_found())
        db = mock.Mock()
        self.patch("mariadb", return_value=db)
        flags = {}
        messages, offline, waking, cached_at = baton._fetch_conversation(
            SID, 20, False, flags=flags)
        self.assertEqual(messages, CACHED["messages"])
        self.assertTrue(offline)
        self.assertFalse(waking)
        self.assertEqual(cached_at, CACHED["at"])
        self.assertTrue(flags.get("gone"))
        # 一覧・振り分けからは外すが、保存した会話は残して gone に印を付ける。
        db.forget_session.assert_called_once_with(SID, keep_messages=True)
        self.assertNotIn(SID, baton.SESSION_BACKEND)
        self.assertNotIn(SID, baton._INDEX["map"])

    def test_404_without_cache_still_raises(self):
        baton.SESSION_BACKEND[SID] = "b"
        self.patch("message_cache_disk_get", return_value=None)
        self.patch("coldstart_asleep", return_value=False)
        self.patch("oc_request", side_effect=not_found())
        flags = {}
        with self.assertRaises(baton.RelayError) as caught:
            baton._fetch_conversation(SID, 20, False, flags=flags)
        self.assertEqual(caught.exception.status, 404)
        self.assertNotIn("gone", flags)

    def test_forgotten_session_with_cache_is_gone_without_upstream(self):
        # 振り分けが消えて gone の印が付いたセッション。宛先が分からないので
        # 上流へは問い合わせず、保存会話を返す（tail でも全件でも）。
        self.patch("session_backend_load", return_value={})
        db = mock.Mock()
        db.is_gone.return_value = True
        self.patch("mariadb", return_value=db)
        self.patch("message_cache_disk_get", return_value=CACHED)
        self.patch("oc_request", side_effect=AssertionError("接続しない"))
        for tail in (True, False):
            flags = {}
            messages, offline, waking, cached_at = baton._fetch_conversation(
                SID, 20, tail, flags=flags)
            self.assertEqual(messages, CACHED["messages"])
            self.assertTrue(offline)
            self.assertEqual(cached_at, CACHED["at"])
            self.assertTrue(flags.get("gone"))

    def test_unknown_session_without_cache_is_not_gone(self):
        # 保存も振り分けも無ければ従来どおり（gone ではない）。
        self.patch("session_backend_load", return_value={})
        db = mock.Mock()
        db.is_gone.return_value = False
        self.patch("mariadb", return_value=db)
        self.patch("message_cache_disk_get", return_value=None)
        self.patch("coldstart_asleep", return_value=False)
        self.patch("oc_request", side_effect=baton.RelayError("停止中", 503))
        flags = {}
        with self.assertRaises(baton.RelayError):
            baton._fetch_conversation(SID, 20, True, flags=flags)
        self.assertNotIn("gone", flags)

    def test_session_gone_is_false_when_store_missing_or_broken(self):
        with mock.patch.object(baton, "mariadb", return_value=None):
            self.assertFalse(baton.session_gone(SID))
        db = mock.Mock()
        db.is_gone.side_effect = RuntimeError("db down")
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertFalse(baton.session_gone(SID))
        db.is_gone.side_effect = None
        db.is_gone.return_value = True
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertTrue(baton.session_gone(SID))


class GonePayloadTest(unittest.TestCase):
    """messages_view の offline 応答に gone が載る。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(baton, "CONFIG_DIR", Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=tmp.name, token="",
                                              require_email="", oidc=None)
        baton.SESSION_BACKEND.clear()
        self.addCleanup(baton.SESSION_BACKEND.clear)

    def test_messages_view_sets_gone_flag(self):
        def fake(session_id, limit, tail, flags=None, background=False):
            if flags is not None:
                flags["gone"] = True
            return (CACHED["messages"], True, False, CACHED["at"])

        fetch = mock.patch.object(baton, "_fetch_conversation", side_effect=fake)
        fetch.start()
        self.addCleanup(fetch.stop)
        out = self.handler.list_messages({"sessionID": [SID], "limit": ["20"]})
        self.assertTrue(out["offline"])
        self.assertTrue(out["gone"])
        self.assertNotIn("waking", out)

    def test_fetch_conversation_receives_flags(self):
        calls = []

        def fake(session_id, limit, tail, flags=None, background=False):
            calls.append(flags)
            if flags is not None:
                flags["gone"] = True
            return ([], True, False, 0)

        with mock.patch.object(baton, "_fetch_conversation", side_effect=fake):
            out = self.handler.list_messages({"sessionID": [SID], "limit": ["20"]})
        self.assertIsInstance(calls[0], dict)
        self.assertTrue(out["gone"])


class ForgetKeepMessagesTest(unittest.TestCase):
    def test_keep_messages_skips_message_delete_and_marks_gone(self):
        store = object.__new__(baton.MariaDBCache)
        captured = {}
        store._run = lambda statements, reads=False: captured.setdefault("s", statements)
        store.forget_session(SID, keep_messages=True)
        sql = " ".join(s for s, _ in captured["s"])
        self.assertIn("DELETE FROM `sessions`", sql)
        self.assertIn("DELETE FROM `session_backend`", sql)
        self.assertIn("INSERT INTO `gone_sessions`", sql)
        self.assertNotIn("DELETE FROM `messages`", sql)
        self.assertNotIn("message_at", sql)

    def test_full_forget_removes_messages_and_gone_mark(self):
        store = object.__new__(baton.MariaDBCache)
        captured = {}
        store._run = lambda statements, reads=False: captured.setdefault("s", statements)
        store.forget_session(SID)
        sql = " ".join(s for s, _ in captured["s"])
        self.assertIn("DELETE FROM `messages`", sql)
        self.assertIn("DELETE FROM `message_at`", sql)
        self.assertIn("DELETE FROM `gone_sessions`", sql)

    def test_forget_missing_session_keeps_messages_by_default(self):
        db = mock.Mock()
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertTrue(baton.forget_missing_session(SID, not_found()))
        db.forget_session.assert_called_once_with(SID, keep_messages=True)
        db.reset_mock()
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertTrue(baton.forget_missing_session(SID, not_found(),
                                                         keep_messages=False))
        db.forget_session.assert_called_once_with(SID)


class GoneUITest(unittest.TestCase):
    def test_wake_bar_shown_while_starting(self):
        # 「起動して読み込む」・自動起動の待ちの間も、応答が返るまで
        # 本文に生成中と同じバーを出す。
        fn = SOURCE[SOURCE.index("function startWake()"):]
        fn = fn[:fn.index("function maybeAutoWake")]
        self.assertIn("state.currentWaking = true;", fn)
        self.assertIn("renderMessages(state.lastMessages || []);", fn)
        self.assertIn("state.currentWaking = false;", fn)

    def test_gone_notice_and_no_wake_button(self):
        self.assertIn("⚠️ このセッションは OpenCode 側に見つかりません（削除された可能性があります）。保存した会話を表示しています", SOURCE)
        self.assertIn("if (data && data.gone) {", SOURCE)
        self.assertIn('if (wakeBtn) wakeBtn.style.display = "none";', SOURCE)
        self.assertIn("このセッションは OpenCode 側に見つかりません（削除された可能性があります）", SOURCE)
        self.assertIn("function showLogGone()", SOURCE)

    def test_gone_error_does_not_autowake_and_stops_poll(self):
        fn = SOURCE[SOURCE.index("function maybeAutoWake(data)"):]
        fn = fn[:fn.index("$(\"offline-wake\").onclick")]
        self.assertIn("data.gone", fn)
        self.assertIn("if (sessionGoneError(error)) {", SOURCE)
        self.assertIn("if (state.poll) { clearInterval(state.poll); state.poll = null; }", SOURCE)
        self.assertIn('setStatus("このセッションは OpenCode 側に見つかりません（削除された可能性があります）。一覧から外しました");', SOURCE)

    def test_server_side_pieces(self):
        self.assertIn("def _is_session_not_found(error):", SOURCE)
        self.assertIn('payload["gone"] = True', SOURCE)
        self.assertIn("def forget_session(self, session_id, keep_messages=False):", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class SessionGoneErrorTest(unittest.TestCase):
    def test_cases(self):
        marker = "// --- session gone (shared, testable) ---"
        end = "// --- /session gone ---"
        block = SOURCE[SOURCE.index(marker) + len(marker):SOURCE.index(end)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const err = (status, message) => ({ status: status, message: message });
check("404 not found", sessionGoneError(err(404, "OpenCode GET /api/session/ses_x/message が 404 を返しました: Session not found: ses_x")), true);
check("503 waking", sessionGoneError(err(503, "起動中")), false);
check("404 other", sessionGoneError(err(404, "Location not found: /x")), false);
check("timeout", sessionGoneError({ timeout: true, message: "タイムアウトしました" }), false);
check("null", sessionGoneError(null), false);
console.log("ok");
'''
        subprocess.run(["node", "-e", script], check=True, cwd=ROOT)


if __name__ == "__main__":
    unittest.main()
