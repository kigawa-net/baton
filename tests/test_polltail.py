import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- poll tail signature (shared, testable) ---"
END = "// --- /poll tail signature ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TailSigTest(unittest.TestCase):
    def test_tail_sig(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const tail = (lastText, running) => ({
  messages: [{ role: "assistant", id: "m2", text: lastText }],
  running,
});
check("same-content-same-state", tailSigOf(tail("a", true)) === tailSigOf(tail("a", true)), true);
check("text-changed", tailSigOf(tail("a", true)) === tailSigOf(tail("b", true)), false);
check("running-flipped", tailSigOf(tail("a", true)) === tailSigOf(tail("a", false)), false);
check("empty-tail", tailSigOf(null) === tailSigOf({}), true);
console.log("tailsig OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("tailsig OK", result.stdout)


class PollTailWiringTest(unittest.TestCase):
    def test_poll_uses_tail_check(self):
        # ポーリングは末尾だけで差分確認し、変化が無ければフル取得しない
        # （実行中の3秒ポーリングでフル履歴=数MBを取り続けないため）。
        idx = SOURCE.index("async function loadMessagesInner(opts)")
        block = SOURCE[idx:idx + 2200]
        self.assertIn("if (opts && opts.poll) {", block)
        self.assertIn('"&limit=15&tail=1"', block)
        self.assertIn("if (sig === state.lastTailSig) return;", block)
        # 実行状態が変わったときはフル取得に落ちる（未読化・完了通知を通す）。
        self.assertIn("!!tail.running === state.messageRunning", block)
        # シグネチャはフル取得後に更新する。
        self.assertIn("state.lastTailSig = tailSigOf({ messages: data.messages || [], running: !!data.running });", SOURCE)

    def test_start_polling_passes_poll_flag(self):
        # v0.10.494 でタイマー本体は runPolling に分かれた（起動ジッターのため）。
        # 導線が変わっても poll: true が保たれていることを検証する。
        start = SOURCE.index("function startPolling()")
        body = SOURCE.index("function runPolling(startedAt, ticks0)")
        block = SOURCE[start:body] + SOURCE[body:body + 1600]
        self.assertIn("await loadMessages({ poll: true });", block)
        # 見守り終わりの最終取得はフルのままだが、通常 tick は poll 経由。

    def test_poll_full_fetch_uses_display_window(self):
        # ポーリング（変化があったとき）のフル取得は、表示に必要な分だけ取る
        # （v0.10.502）。全件（3000件）を返答のたびに取ると 6時間で158件・
        # 最大30.1秒かかった（2026-12-22 の実測）。
        idx = SOURCE.index("const pollLimit = Math.max(")
        block = SOURCE[idx:idx + 460]
        self.assertIn("(opts && opts.poll) ? pollLimit : 3000", block)
        # 表示窓（state.messageLimit）に1ページ分の余裕。少なすぎないよう 400 で下支え。
        self.assertIn("Number(state.messageLimit) || DEFAULT_MESSAGE_LIMIT", block)
        self.assertIn("MESSAGE_LIMIT_STEP, 400", block)
        # 開いたとき（poll でない）は従来どおり全件を取り直す（ズレ防止）。
        self.assertIn(": 3000", block)
        # 実際のリクエストに fetchLimit を渡している。
        self.assertIn('"&limit=" + fetchLimit', block)

    def test_fast_tail_short_history_skips_full_fetch(self):
        # 100件未満かつ生メッセージのページが打ち切られていない＝全履歴が
        # 1ページに収まっている。作成直後の空セッションや短い会話で余分な
        # 全件取得（limit=3000）を待たない。表示発言はツール実行を畳むので、
        # render 後の件数だけでは判定せず truncated を必ず見る。
        self.assertIn("if ((tail.messages || []).length < 100 && !tail.truncated) {", SOURCE)
        idx = SOURCE.index("if ((tail.messages || []).length < 100 && !tail.truncated) {")
        block = SOURCE[idx:idx + 1200]
        self.assertIn("state.lastTailSig = tailSigOf", block)
        self.assertIn("markSessionRead(state.current, localStorage);", block)
        self.assertIn("return;", block)

    def test_truncated_fast_tail_falls_through_to_full_fetch(self):
        # ツール実行だけの生メッセージが100件を超えると、先出しの表示発言は
        # 100件未満（0件のこともある）でも古い履歴が残っている。先出しで
        # return せず全件取得へ進む。
        idx = SOURCE.index("if (opts && opts.fast) {")
        body = SOURCE.index("if ((tail.messages || []).length < 100 && !tail.truncated) {", idx)
        end = SOURCE.index("return;", body)
        # return の後に full 取得のコードがあり、early return が条件付き。
        self.assertGreater(SOURCE.index("const pollLimit = Math.max(", idx), end)

    def test_state_fields(self):
        self.assertIn("lastTailSig: null, lastTailMsgSig: null", SOURCE)

    def test_select_resets_tail_sig(self):
        # 別セッションの末尾シグネチャを引き継ぐと、送信直後の poll が
        # 「変化なし」で早期 return して新しい会話を描画しないことがある。
        idx = SOURCE.index("async function selectSession")
        block = SOURCE[idx:SOURCE.index("// --- mobile view", idx)]
        for name in ("state.lastTailSig = null;", "state.lastTailMsgSig = null;",
                     "state.lastTailBarSig = null;", "state.splicedPolls = 0;"):
            self.assertIn(name, block)


if __name__ == "__main__":
    unittest.main()
