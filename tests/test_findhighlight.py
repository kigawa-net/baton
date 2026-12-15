import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class FindHighlightWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 検索で飛んだ発言の中の一致語を強調し、閉じるときに片付ける。
        self.assertIn("function clearFindHighlight()", SOURCE)
        self.assertIn("function highlightFindInElement(el, query)", SOURCE)
        self.assertIn(".msg mark.findhit { background:var(--accent); color:var(--bg);", SOURCE)
        idx = SOURCE.index("function moveFind(delta)")
        block = SOURCE[idx:idx + 600]
        self.assertIn("clearFindHighlight();", block)
        self.assertIn("highlightFindInElement(el, $(\"find-input\").value);", block)
        # 検索語を変えたら前の強調は消す（位置が変わるため）。
        self.assertIn('$("find-input").addEventListener("input", () => { clearFindHighlight(); refreshFind(true); });', SOURCE)
        idx = SOURCE.index("function closeFind()")
        self.assertIn("clearFindHighlight();", SOURCE[idx:idx + 300])
        # flashMessage は対象要素を返す（強調のため）。
        idx = SOURCE.index("function flashMessage(message)")
        self.assertIn("return el;", SOURCE[idx:idx + 400])


@unittest.skipUnless(shutil.which("node"), "node is required")
class FindHighlightRuntimeTest(unittest.TestCase):
    def test_wraps_matches(self):
        start = "function highlightFindInElement(el, query)"
        end = "function moveFind(delta)"
        helpers = SOURCE[SOURCE.index(start):SOURCE.index(end)]
        ranges_start = "// 検索語の一致位置を求める"
        ranges_end = "function fillHighlight(el, text, query)"
        ranges = SOURCE[SOURCE.index(ranges_start):SOURCE.index(ranges_end)]
        script = r'''
global.NodeFilter = { SHOW_TEXT: 4, FILTER_REJECT: 2, FILTER_ACCEPT: 1 };
global.document = {
  createTreeWalker(el, what, filter) {
    let at = -1;
    return {
      currentNode: null,
      nextNode() {
        at += 1;
        const node = el.nodes[at];
        if (!node) return false;
        this.currentNode = node;
        return filter.acceptNode(node) === NodeFilter.FILTER_ACCEPT;
      },
    };
  },
  createDocumentFragment() {
    return { parts: [], appendChild(item) { this.parts.push(item); } };
  },
  createTextNode(text) { return { kind: "text", text }; },
  createElement(tag) { return { kind: "mark", tag, textContent: "", className: "" }; },
};
''' + ranges + helpers + r'''
function node(value) {
  const parent = {
    nodeName: "DIV",
    replaced: [],
    replaceChild(frag, old) { this.replaced.push({frag, old}); },
    normalize() {},
  };
  return { nodeValue: value, parentNode: parent, nodeName: "#text" };
}
const a = node("abc と abc");
const b = node("関係なし");
const blank = node("   ");
const el = { nodes: [a, b, blank] };
const n = highlightFindInElement(el, "abc");
function check(name, cond) {
  if (!cond) { console.error(name + " failed"); process.exit(1); }
}
check("count", n === 2);
check("replaced", a.parentNode.replaced.length === 1 && b.parentNode.replaced.length === 0);
const parts = a.parentNode.replaced[0].frag.parts;
check("parts", parts.length === 3);
check("mark1", parts[0].kind === "mark" && parts[0].textContent === "abc" && parts[0].className === "findhit");
check("space", parts[1].kind === "text" && parts[1].text === " と ");
check("mark2", parts[2].kind === "mark" && parts[2].textContent === "abc");
check("blank-skipped", blank.parentNode.replaced.length === 0);
check("empty-query", highlightFindInElement(el, "   ") === 0);
console.log("findhighlight OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("findhighlight OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
