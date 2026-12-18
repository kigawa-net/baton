import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class QuickFilterTest(unittest.TestCase):
    def test_filter_sort_limit(self):
        script = extract("quickFilter") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const sessions = [
  { id: "s1", title: "Baton UI", directory: "/dev/baton", updated: 100 },
  { id: "s2", title: "Infra", directory: "/dev/infra", updated: 300 },
  { id: "s3", title: "Baton docs", directory: "/dev/site", updated: 200 },
];
check("all-sorted", quickFilter(sessions, "", 10).map((s) => s.id), ["s2", "s3", "s1"]);
check("title", quickFilter(sessions, "baton", 10).map((s) => s.id), ["s3", "s1"]);
check("path", quickFilter(sessions, "/dev/infra", 10).map((s) => s.id), ["s2"]);
check("multi-term", quickFilter(sessions, "baton ui", 10).map((s) => s.id), ["s1"]);
check("limit", quickFilter(sessions, "", 2).map((s) => s.id), ["s2", "s3"]);
check("no-match", quickFilter(sessions, "zzz", 10).map((s) => s.id), []);
check("empty", quickFilter(null, "", 10), []);
console.log("quickfilter OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("quickfilter OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class UsagePercentTest(unittest.TestCase):
    def test_percent(self):
        script = extract("usagePercent") + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("half", usagePercent(25, 50), 50);
check("round", usagePercent(1, 3), 33);
check("zero-total", usagePercent(5, 0), 0);
check("negative-total", usagePercent(5, -1), 0);
console.log("usagepercent OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("usagepercent OK", result.stdout)


class StatsUiWiringTest(unittest.TestCase):
    def test_elements_present(self):
        for marker in ('id="quick-open"', 'id="quick-dialog"', 'id="quick-input"',
                       'id="quick-list"',
                       'id="search"', 'kbMoveIndex', 'paintKbActive',
                       'moveKbSelection', 'activateKbSelection', 'ui:listkey',
                       '.sessionrow.kb-active', '"kb-active"',
                       'baton-keys-hint', 'j/k で移動'):
            self.assertIn(marker, SOURCE)
        self.assertIn('"ui:listkey": "一覧のキー操作"', SOURCE)
        self.assertIn("usagerow", SOURCE)
        self.assertIn("openQuickSwitch", SOURCE)
        # collapse-all/expand-all（全プロジェクト閉じる/開く）と setAllCollapsed は
        # 5日間で未使用のため削除済み（v0.10.416）。見出しクリックの開閉は残る。


@unittest.skipUnless(shutil.which("node"), "node is required")
class ListKeysTest(unittest.TestCase):
    def test_move_index(self):
        script = extract("kbMoveIndex") + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("empty", kbMoveIndex([], -1, 1), -1);
check("null", kbMoveIndex(null, -1, 1), -1);
check("first-down", kbMoveIndex(["a", "b", "c"], -1, 1), 0);
check("first-up", kbMoveIndex(["a", "b", "c"], -1, -1), 0);
check("step-down", kbMoveIndex(["a", "b", "c"], 0, 1), 1);
check("step-up", kbMoveIndex(["a", "b", "c"], 2, -1), 1);
check("clamp-bottom", kbMoveIndex(["a", "b", "c"], 2, 1), 2);
check("clamp-top", kbMoveIndex(["a", "b", "c"], 0, -1), 0);
check("out-of-range", kbMoveIndex(["a", "b"], 9, 1), 1);
check("single", kbMoveIndex(["a"], -1, 1), 0);
console.log("listkeys OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("listkeys OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ListKeysDomTest(unittest.TestCase):
    def test_wiring_with_stub_dom(self):
        script = ("var state = {kbId: null};\n"
                  "var selected = [];\n"
                  "function $(id) { return {value: '', focus: function () {}}; }\n"
                  "function usageRecord() {}\n"
                  "function usageRecordServer() {}\n"
                  "function selectSession(id) { selected.push(id); }\n"
                  "var localStorage = {getItem: function () { return null; }, setItem: function () {}};\n"
                  "function makeRow(id) {\n"
                  "  const set = new Set();\n"
                  "  const row = {dataset: {key: 's:' + id}, _set: set, _scrolled: false,\n"
                  "    classList: {add: function (c) { set.add(c); },\n"
                  "      remove: function (c) { set.delete(c); }},\n"
                  "    scrollIntoView: function () { this._scrolled = true; }};\n"
                  "  row._btn = {click: function () { selectSession(row.dataset.key.slice(2)); }};\n"
                  "  return row;\n"
                  "}\n"
                  "var rows = [makeRow('a'), makeRow('b'), makeRow('c')];\n"
                  "var box = {\n"
                  "  querySelectorAll: function (sel) {\n"
                  "    if (sel === '.sessionrow.kb-active')\n"
                  "      return rows.filter((r) => r._set.has('kb-active'));\n"
                  "    if (sel === '#sessions [data-key^=\"s:\"]') return rows;\n"
                  "    return [];\n"
                  "  },\n"
                  "  querySelector: function (sel) {\n"
                  "    const m = /\\[data-key=\"s:([^\"]+)\"\\]/.exec(sel);\n"
                  "    const row = m && rows.find((r) => r.dataset.key === 's:' + m[1]);\n"
                  "    if (!row) return null;\n"
                  "    if (/button\\.session$/.test(sel)) return row._btn;\n"
                  "    return row;\n"
                  "  }};\n"
                  "var document = {\n"
                  "  getElementById: function (id) { return id === 'sessions' ? box : null; },\n"
                  "  querySelectorAll: function (sel) { return box.querySelectorAll(sel); },\n"
                  "  querySelector: function (sel) { return box.querySelector(sel); }};\n"
                  + extract("kbMoveIndex") + extract("paintKbActive")
                  + extract("moveKbSelection") + extract("activateKbSelection") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
moveKbSelection(1);
check("first", state.kbId, "a");
check("highlight", rows[0]._set.has("kb-active"), true);
check("scrolled", rows[0]._scrolled, true);
moveKbSelection(1);
check("second", state.kbId, "b");
check("moved-class", [rows[0]._set.has("kb-active"), rows[1]._set.has("kb-active")], [false, true]);
moveKbSelection(1); moveKbSelection(1);
check("clamp", state.kbId, "c");
moveKbSelection(-1);
check("up", state.kbId, "b");
// 再描画で行が作り直されても位置を復元できる
rows = [makeRow("a"), makeRow("b"), makeRow("c")];
state.kbId = "b";
paintKbActive(box);
check("repaint", rows[1]._set.has("kb-active"), true);
const ok = activateKbSelection();
check("activated", ok, true);
check("selected", selected, ["b"]);
state.kbId = "zzz";
check("missing", activateKbSelection(), false);
console.log("listkeys-dom OK");
''')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("listkeys-dom OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
