"""接続中（readyState 0）の WebSocket に resize を send して InvalidStateError にならない。"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TermResizeStateTest(unittest.TestCase):
    def test_no_send_while_connecting(self):
        source = (ROOT / "baton").read_text(encoding="utf-8")

        def fn(name):
            m = re.search(r"function\s+" + name + r"\([\s\S]*?\n\}\n", source)
            self.assertIsNotNone(m, name)
            return m.group(0)

        script = (
            "const activeTerm = () => null;\n"
            + "function termWsAlive(entry) { return !!(entry && entry.ws && entry.ws.readyState <= 1); }\n"
            + fn("sendTermResize")
            + r'''
const sent = [];
function mk(state, throws) {
  return { fit: { fit() {} }, term: { cols: 80, rows: 24 },
    ws: { readyState: state, send(m) { if (throws) throw new DOMException("x", "InvalidStateError"); sent.push(m); } } };
}
sendTermResize(mk(0, true));   // 接続中: 送らない・例外なし
sendTermResize(mk(1, false));  // OPEN: 送る
sendTermResize(mk(1, true));   // send が投げても例外を外に出さない
sendTermResize(mk(3, false));  // CLOSED: 送らない
if (sent.length !== 1) { console.error("sent", sent.length); process.exit(1); }
'''
        )
        r = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)


if __name__ == "__main__":
    unittest.main()
