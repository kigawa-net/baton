import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- poll tail splice (shared, testable) ---"
END = "// --- /poll tail splice ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class TailSpliceTest(unittest.TestCase):
    def test_splice(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const msg = (role, id, index, text) => ({ role, id, index, text: text || (id + " の本文") });
const seq = (n, from) => Array.from({length: n}, (_, i) => msg("assistant", "m" + ((from || 0) + i), (from || 0) + i));

// 追加: 末尾に5件増えた（25件表示のところへ15件の tail）。継ぎ足して30件になる。
check("append", spliceTailMessages(seq(25), seq(30).slice(-15), 15), seq(30));

// 末尾の本文が編集された（id は同じ）。tail（サーバーの今の状態）の内容で差し替わる。
const tailEdited = seq(25).slice(-15);
tailEdited[14].text = "編集後";
const want = seq(25).slice(0, 10).concat(tailEdited);
check("edit-tail", spliceTailMessages(seq(25), tailEdited, 15), want);

// 前回の描画が無い（空）。継ぎ足せないのでフル取得。
check("no-cached", spliceTailMessages([], seq(15), 15), null);

// 会話全体が tailLimit 未満。縮み（巻き戻し）を見抜けないのでフル取得に任せる。
check("short", spliceTailMessages(seq(10), seq(10), 15), null);

// truncated の tail は表示発言が15件未満でも、古い生メッセージが残っているので
// 末尾と照合して継ぎ足す（ツール実行が多い会話のポーリング用）。
check("short-truncated-no-cached", spliceTailMessages([], seq(15), 15, true), null);
check("short-truncated-edit", spliceTailMessages(seq(25), [msg("assistant", "m24", 24, "改")], 15, true),
  seq(24).concat([msg("assistant", "m24", 24, "改")]));

// 15件以上の嵐。tail の先頭が cached に無い。
check("burst", spliceTailMessages(seq(25), seq(40).slice(-15), 15), null);

// 巻き戻し（末尾が別の列に変わった）。途中で一致しなくなるのでフル取得。
check("rewind", spliceTailMessages(seq(25), seq(22).slice(-15), 15), null);

// 同じ id の質問グループ（index が違う）も index で揃えて継ぎ足せる。
const dup = (n) => Array.from({length: n}, (_, i) => msg("question", "q" + Math.floor(i / 2), i));
check("dup-id", spliceTailMessages(dup(16), dup(18).slice(-15), 15), dup(18));

// 入力は書き換えない。戻り値は新しい配列。
const c = seq(25);
const t = seq(30).slice(-15);
const r = spliceTailMessages(c, t, 15);
check("not-mutated", [c.length, t.length], [25, 15]);
check("new-array", r === c, false);
console.log("splice OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("splice OK", result.stdout)


class PollSpliceWiringTest(unittest.TestCase):
    def test_poll_splice_wiring(self):
        # 実行中のポーリングは、発言が変わっても表示中の配列へ末尾を継ぎ足して
        # フル取得（数百件・数MB）を避ける。継ぎ足せないときだけフル取得。
        idx = SOURCE.index("async function loadMessagesInner(opts)")
        block = SOURCE[idx:idx + 4200]
        self.assertIn("let data = null;", block)
        self.assertIn("state.messagesFor === sid", block)
        self.assertIn("spliceTailMessages(state.lastMessages, tail.messages, 15, !!tail.truncated)", block)
        self.assertIn("inbox: state.inboxCount, spliced: true", block)
        # 継ぎ足しの連続に上限（inbox などの周辺情報を新しくするため）。
        self.assertIn("(state.splicedPolls || 0) < 8", block)
        # フル取得は継ぎ足せなかったときだけ。ガードは pollLimit の定義より前。
        guard = SOURCE.index("if (!data) {", idx)
        poll_limit = SOURCE.index("const pollLimit = Math.max(", idx)
        self.assertLess(guard, poll_limit)
        fetch_block = SOURCE[guard:guard + 900]
        self.assertIn("state.splicedPolls = 0;", fetch_block)

    def test_state_fields(self):
        self.assertIn("splicedPolls: 0 }", SOURCE)


if __name__ == "__main__":
    unittest.main()
