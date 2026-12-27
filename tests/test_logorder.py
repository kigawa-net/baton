import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- log order (shared, testable) ---"
END = "// --- /log order ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class LogOrderTest(unittest.TestCase):
    def test_place_log_item(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
// 最小の擬似 DOM。insertBefore のうち、既に子の要素を動かしたものだけ数える。
function makeLog() {
  const kids = [];
  return {
    kids, inserts: 0, moves: 0,
    get firstElementChild() { return kids[0] || null; },
    insertBefore(node, ref) {
      const from = kids.indexOf(node);
      if (from >= 0) { kids.splice(from, 1); this.moves += 1; } else this.inserts += 1;
      const at = ref ? kids.indexOf(ref) : kids.length;
      if (at < 0) kids.push(node); else kids.splice(at, 0, node);
      return node;
    },
  };
}
function makeEl(log, key) {
  const writes = { mk: 0, ms: 0 };
  const data = {};
  return {
    writes,
    dataset: {
      get mk() { return data.mk; }, set mk(v) { writes.mk += 1; data.mk = v; },
      get ms() { return data.ms; }, set ms(v) { writes.ms += 1; data.ms = v; },
    },
    get nextElementSibling() {
      const i = log.kids.indexOf(this);
      return i >= 0 ? (log.kids[i + 1] || null) : null;
    },
  };
}
const drop = (log, el) => { const i = log.kids.indexOf(el); if (i >= 0) log.kids.splice(i, 1); };
// renderMessages の差分ループと同じ進め方で placeLogItem を呼ぶ。
function render(log, items) {
  const seen = new Set();
  const old = new Map();
  for (const el of [...log.kids]) old.set(el.dataset.mk, el);
  let prev = null;
  for (const item of items) {
    seen.add(item.key);
    let el = old.get(item.key) || null;
    if (el) {
      old.delete(item.key);
      if (el.dataset.ms !== item.sig) { drop(log, el); el = null; }
    }
    if (!el) el = makeEl(log, item.key);
    placeLogItem(log, el, item, prev);
    prev = el;
  }
  for (const [key, el] of old) if (!seen.has(key)) drop(log, el);
}
const keys = (log) => log.kids.map((el) => el.dataset.mk);
const items = (n, from) => Array.from({length: n}, (_, i) => ({key: "m" + ((from || 0) + i), sig: "s" + ((from || 0) + i)}));

// 初回は末尾への追加だけ。並びは items どおり。
const log = makeLog();
render(log, items(200));
check("build-order", keys(log), items(200).map((i) => i.key));
check("build-no-move", [log.inserts, log.moves], [200, 0]);

// 変わっていない再描画では DOM を触らない（署名の書き込みもしない）。
const before = { inserts: log.inserts, moves: log.moves };
const writesBefore = log.kids.reduce((n, el) => n + el.writes.mk + el.writes.ms, 0);
render(log, items(200));
check("same-no-dom", [log.inserts - before.inserts, log.moves - before.moves], [0, 0]);
check("same-no-dataset", log.kids.reduce((n, el) => n + el.writes.mk + el.writes.ms, 0) - writesBefore, 0);

// 末尾の発言が変わった：作り直すのはその1つだけ。
render(log, items(199).concat([{key: "m199", sig: "s-changed"}]));
check("tail-change", [log.inserts - before.inserts, log.moves - before.moves], [1, 0]);
check("tail-order", keys(log).slice(-2), ["m198", "m199"]);

// 真ん中に1つ増えた：増えた分の挿入だけ。
const mid = makeLog();
render(mid, items(10));
const b2 = { inserts: mid.inserts, moves: mid.moves };
render(mid, items(5).concat([{key: "new", sig: "n"}]).concat(items(5, 5)));
check("middle-insert", [mid.inserts - b2.inserts, mid.moves - b2.moves], [1, 0]);
check("middle-order", keys(mid).slice(4, 7), ["m4", "new", "m5"]);

// 消える要素が間に残っている：正しい位置へ動かして、呼び出し側が後で消す。
const stale = makeLog();
const a = makeEl(stale, "a"), x = makeEl(stale, "x"), b = makeEl(stale, "b");
a.dataset.mk = "a"; a.dataset.ms = "1"; x.dataset.mk = "x"; b.dataset.mk = "b"; b.dataset.ms = "1";
for (const el of [a, x, b]) stale.kids.push(el);
render(stale, [{key: "a", sig: "1"}, {key: "b", sig: "1"}]);
check("stale-moved", [stale.moves, keys(stale)], [1, ["a", "b"]]);

// 並び替え：items の並びに直る。
const rev = makeLog();
render(rev, items(5));
render(rev, items(5).reverse());
check("reorder", keys(rev), ["m4", "m3", "m2", "m1", "m0"]);

// 先頭に増えた：既存は1つずつ後ろへ動くだけ（作り直さない）。
const head = makeLog();
render(head, items(5));
const b3 = { inserts: head.inserts };
render(head, [{key: "first", sig: "f"}].concat(items(5)));
check("head-insert", [head.inserts - b3.inserts, keys(head).slice(0, 3)], [1, ["first", "m0", "m1"]]);
console.log("logorder OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("logorder OK", result.stdout)


class LogOrderWiringTest(unittest.TestCase):
    def test_render_messages_places_without_reappend(self):
        # 差分描画は、正しい位置にある要素を付け直さない（placeLogItem）。
        # 並び順どおりに appendChild で全部を付け直すと、どの発言も一度外して
        # 入れ直され、表示件数に比例して重くなるため。
        idx = SOURCE.index("function renderMessages(messages, opts) {")
        block = SOURCE[idx:idx + 24000]
        self.assertIn("placeLogItem(log, el, item, prev);", block)
        self.assertIn("let prev = null;", block)
        self.assertNotIn("log.appendChild(el);", block)
        # 呼び出しの直後に基準（直前の発言の要素）を進める。
        at = block.index("placeLogItem(log, el, item, prev);")
        self.assertIn("prev = el;", block[at:at + 60])

    def test_helper_only_moves_when_needed(self):
        idx = SOURCE.index(START)
        block = SOURCE[idx:SOURCE.index(END)]
        self.assertIn("if (el !== place) log.insertBefore(el, place);", block)
        # 署名が同じなら属性へ書き直さない。
        self.assertIn("if (el.dataset.ms !== item.sig) el.dataset.ms = item.sig;", block)


if __name__ == "__main__":
    unittest.main()
