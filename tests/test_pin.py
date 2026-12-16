import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    import re
    pattern = re.compile(r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


class PinWiringTest(unittest.TestCase):
    def test_ui_and_sorting(self):
        self.assertIn('<button id="pin" class="secondary" disabled title="このセッションをプロジェクトの先頭に固定する">先頭に固定</button>', SOURCE)
        self.assertIn('$("pin").onclick = () => {', SOURCE)
        self.assertIn('usageRecord(localStorage, "ui:pin");', SOURCE)
        self.assertIn('$("pin").textContent = isPinned(session.id) ? "固定を解除" : "先頭に固定";', SOURCE)
        # 行・⌘K の両方に固定の印を出す。
        self.assertIn('(flags.pinned ? "📌 " : "")', SOURCE)
        self.assertIn('(isPinned(session.id) ? "📌 " : "")', SOURCE)
        # 並び替えは固定を最優先にする。
        self.assertIn("return sessionRank(!!fa.pending, fa.unread, fa.active, !!fa.pinned)", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class PinQuickFilterTest(unittest.TestCase):
    def test_pinned_first_in_quick_switch(self):
        script = extract("quickFilter") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const list = [
  { id: "a", title: "A", updated: 100 },
  { id: "b", title: "B", updated: 300 },
  { id: "c", title: "C", updated: 200 },
];
check("updated-order-without-pin", quickFilter(list, "", 10), ["b", "c", "a"].map((id) => list.find((x) => x.id === id)));
check("pinned-first", quickFilter(list, "", 10, ["a"]).map((x) => x.id), ["a", "b", "c"]);
check("pinned-and-updated", quickFilter(list, "", 10, ["c", "a"]).map((x) => x.id), ["c", "a", "b"]);
check("pinned-limit", quickFilter(list, "", 1, ["a"]).map((x) => x.id), ["a"]);
check("pinned-set", quickFilter(list, "", 10, new Set(["a"])).map((x) => x.id), ["a", "b", "c"]);
console.log("pinfilter OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("pinfilter OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class PinRuntimeTest(unittest.TestCase):
    def test_helpers_and_rank(self):
        script = (extract("loadPinnedIds") + extract("pinToggle") + extract("sessionRank")
                  + extract("sortSessionsVisible") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function mk(items) {
  return { getItem: (k) => (k === "baton-pinned" ? JSON.stringify(items) : null) };
}
check("empty", loadPinnedIds({getItem: () => null}), []);
check("broken", loadPinnedIds({getItem: () => "{bad"}), []);
check("filter", loadPinnedIds({getItem: () => JSON.stringify(["a", 1, "", "b"])}), ["a", "b"]);
check("add", pinToggle(["a"], "b"), ["a", "b"]);
check("remove", pinToggle(["a", "b"], "a"), ["b"]);
check("noop", pinToggle(["a"], ""), ["a"]);
check("rank-pinned", sessionRank(false, false, true, true), -1);
check("rank-pending", sessionRank(true, false, false, false), 0);
const list = [{id: "a"}, {id: "b"}, {id: "c"}];
const flags = {a: {pending: true, unread: true, active: false}, b: {unread: false, active: false, pinned: true}, c: {unread: true}};
check("sorted", sortSessionsVisible(list, (s) => flags[s.id]).map((s) => s.id), ["b", "a", "c"]);
console.log("pin OK");
''')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("pin OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
