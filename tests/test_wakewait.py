"""停止中 pod 宛の送信預かり（起動待ち）を、生成中と同じバーで応える表示。

送信は baton の送信待ち（send-queue.json）に入り、pod が上がった時点で
自動で届く。届くまでの起動待ちの間、チャット本文には生成中と同じ動作バー
（「OpenCode を起動中…」）を出す。会話応答の offline ペイロードは baton 側の
預かり件数（queued）を添え、上流へは聞かずに判定する。
"""
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

loader = importlib.machinery.SourceFileLoader("baton_wakewait", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader(loader.name, loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
# import 時の load_routing_state() が実環境の routing.json を読むことがある。
# テストは空の状態から始める。
baton._deprecated_models.clear()
baton._auth_avoid_until.clear()


class QueuedCountTest(unittest.TestCase):
    """baton が預かっている送信待ちの件数（セッションごと）。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfgdir = Path(tmp.name)
        patch = mock.patch.object(baton, "CONFIG_DIR", self.cfgdir)
        patch.start()
        self.addCleanup(patch.stop)

    def write_queue(self, items):
        (self.cfgdir / "send-queue.json").write_text(
            json.dumps({"queue": items, "failures": []}), encoding="utf-8")

    def test_counts_only_target_session(self):
        self.write_queue([
            {"id": "q1", "sessionID": "ses_x"},
            {"id": "q2", "sessionID": "ses_x"},
            {"id": "q3", "sessionID": "ses_y"},
            {"id": "q4"},  # 新規セッション宛（sessionID 無し）
        ])
        self.assertEqual(baton.queued_count_for_session("ses_x"), 2)
        self.assertEqual(baton.queued_count_for_session("ses_y"), 1)
        self.assertEqual(baton.queued_count_for_session("ses_none"), 0)

    def test_missing_or_broken_file_is_zero(self):
        # ファイルが無くても、壊れていても 0（会話表示は止めない）。
        self.assertEqual(baton.queued_count_for_session("ses_x"), 0)
        (self.cfgdir / "send-queue.json").write_text("{", encoding="utf-8")
        self.assertEqual(baton.queued_count_for_session("ses_x"), 0)

    def test_bad_session_id_is_zero(self):
        self.write_queue([{"id": "q1", "sessionID": "ses_x"}])
        self.assertEqual(baton.queued_count_for_session("not-a-session"), 0)
        self.assertEqual(baton.queued_count_for_session(None), 0)


class OfflineQueuedPayloadTest(unittest.TestCase):
    """offline の会話応答に、baton の預かり件数（queued）を添える。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfgdir = Path(tmp.name)
        (self.cfgdir / "send-queue.json").write_text(json.dumps(
            {"queue": [{"id": "q1", "sessionID": "ses_x"}], "failures": []}),
            encoding="utf-8")
        patch = mock.patch.object(baton, "CONFIG_DIR", self.cfgdir)
        patch.start()
        self.addCleanup(patch.stop)
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=tmp.name, token="",
                                              require_email="", oidc=None)

    def test_offline_payload_carries_queued_and_waking(self):
        fetch = mock.patch.object(baton, "_fetch_conversation",
                                  return_value=([], True, True, 123.0))
        fetch.start()
        self.addCleanup(fetch.stop)
        out = self.handler.list_messages(
            {"sessionID": ["ses_x"], "limit": ["20"], "tail": ["1"]})
        self.assertTrue(out["offline"])
        self.assertTrue(out["waking"])
        self.assertEqual(out["queued"], 1)

    def test_offline_without_queue_reports_zero(self):
        fetch = mock.patch.object(baton, "_fetch_conversation",
                                  return_value=([], True, False, 0))
        fetch.start()
        self.addCleanup(fetch.stop)
        out = self.handler.list_messages(
            {"sessionID": ["ses_none"], "limit": ["20"], "tail": ["1"]})
        self.assertTrue(out["offline"])
        self.assertNotIn("waking", out)
        self.assertEqual(out["queued"], 0)

    def test_online_payload_has_no_queued(self):
        # 稼働中は opencode 側の送信待ち（inbox）で表示するため queued は載せない。
        fetch = mock.patch.object(baton, "_fetch_conversation",
                                  return_value=([], False, False, None))
        fetch.start()
        self.addCleanup(fetch.stop)
        active = mock.patch.object(baton, "active_session_ids", return_value=set())
        active.start()
        self.addCleanup(active.stop)
        inbox = mock.patch.object(baton, "session_inbox_cached",
                                  return_value={"sessionID": "ses_x", "inbox": []})
        inbox.start()
        self.addCleanup(inbox.stop)
        out = self.handler.list_messages({"sessionID": ["ses_x"], "limit": ["20"]})
        self.assertNotIn("offline", out)
        self.assertNotIn("queued", out)


class WakeWaitUITest(unittest.TestCase):
    """チャット本文の「起動待ち」バー（生成中と同じ見た目）。"""

    def test_startup_wait_helper(self):
        self.assertIn("function startupWaitActive(offline, waking, queued)", SOURCE)
        self.assertIn("function startupWaitNow()", SOURCE)
        # 送信の預かり（queued）がある間は起動の窓が切れても待ち続ける。
        self.assertIn("return !!waking || (Number(queued) || 0) > 0;", SOURCE)

    def test_wake_bar_reuses_running_bar(self):
        # 生成中と同じ .running バー（pulse の ●）で応える。
        self.assertIn('items.push({key: "__running", sig: "wake"', SOURCE)
        self.assertIn("OpenCode を起動中…（送信した内容は起動後に自動で届きます）", SOURCE)
        self.assertIn("OpenCode を起動中…（起動後に会話を読み込みます）", SOURCE)
        # 停止ボタンは実行中だけ（起動待ち・記録表示では出さない）。
        self.assertIn("if (!done && !item.wake) {", SOURCE)

    def test_state_tracks_offline_and_queued(self):
        self.assertIn("currentOffline: false, currentWaking: false, currentQueued: 0,",
                      SOURCE)
        self.assertIn("state.currentOffline = !!tail.offline;", SOURCE)
        self.assertIn("state.currentOffline = !!data.offline;", SOURCE)
        # 会話キャッシュにも残す（セッション切替の即表示で同じバーを出す）。
        self.assertIn("offline: !!tail.offline,", SOURCE)
        self.assertIn("offline: !!data.offline,", SOURCE)
        self.assertIn("state.currentOffline = cached ? !!cached.offline : false;",
                      SOURCE)

    def test_poll_reacts_to_bar_change(self):
        # 発言が同じでもバーの入力が変わったら描き直す（出し忘れ・消し忘れ防止）。
        self.assertIn("function tailBarSigOf(tail)", SOURCE)
        self.assertIn("&& tailBarSigOf(tail) === state.lastTailBarSig) {", SOURCE)
        self.assertIn("state.lastTailBarSig = tailBarSigOf(data);", SOURCE)

    def test_offline_bar_hidden_while_waking_or_queued(self):
        # 💤 停止中の帯は、起動中・預かりのある間は隠す（バーが案内を担う）。
        self.assertIn("(Number(data.queued) || 0) > 0) {", SOURCE)

    def test_server_side_pieces(self):
        self.assertIn('payload["queued"] = queued_count_for_session(session_id)',
                      SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class StartupWaitActiveTest(unittest.TestCase):
    def test_cases(self):
        marker = "// --- startup wait (shared, testable) ---"
        end = "// --- /startup wait ---"
        block = SOURCE[SOURCE.index(marker) + len(marker):SOURCE.index(end)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
// 稼働中は待ちではない（実行中バーの担当）。
check("online", startupWaitActive(false, true, 1), false);
// 起動中（waking）は待ち。
check("waking", startupWaitActive(true, true, 0), true);
// 預かりがあれば起動の窓が切れても待ち続ける。
check("queued", startupWaitActive(true, false, 2), true);
// 預かりも起動も無ければ待ちではない（💤 停止中の帯の担当）。
check("idle", startupWaitActive(true, false, 0), false);
console.log("ok");
'''
        subprocess.run(["node", "-e", script], check=True, cwd=ROOT)


if __name__ == "__main__":
    unittest.main()
