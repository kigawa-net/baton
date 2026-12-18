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
class LimitMetersTest(unittest.TestCase):
    def test_normalize_and_worst(self):
        script = "const LIMIT_LABELS = { rolling: 'rolling', weekly: 'weekly', monthly: 'monthly' };\n"
        script += extract("limitMeters") + extract("worstLimit") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const limits = { go: {
  rolling: { percent: 0, limited: false, resetsAt: 1000 },
  weekly: { percent: 100, limited: true, resetsAt: 2000 },
  monthly: { percent: 50, limited: false, resetsAt: 3000 },
}};
check("meters", limitMeters(limits), [
  { key: "rolling", percent: 0, limited: false, resetsAt: 1000 },
  { key: "weekly", percent: 100, limited: true, resetsAt: 2000 },
  { key: "monthly", percent: 50, limited: false, resetsAt: 3000 },
]);
check("worst", worstLimit(limits).key, "weekly");
check("empty", limitMeters(null).map((m) => m.percent), [0, 0, 0]);
check("worst-empty", worstLimit(null).key, "rolling");
const clamp = limitMeters({ go: { weekly: { percent: 140 } } });
check("clamp", clamp[1].percent, 100);
console.log("limits OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("limits OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class FormatTest(unittest.TestCase):
    def test_counts_and_money(self):
        script = extract("formatCount") + extract("formatMoney") + r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + " failed: got " + actual + " want " + expected); process.exit(1); }
}
check("small", formatCount(999), "999");
check("thousands", formatCount(5130), "5,130");
check("k", formatCount(108678), "108.7k");
check("m", formatCount(343079974), "343.1M");
check("b", formatCount(24517049833), "24.5B");
check("nul", formatCount(null), "0");
check("money", formatMoney(5.8278), "$5.83");
check("money-zero", formatMoney(null), "$0.00");
console.log("format OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("format OK", result.stdout)


class UsageStatsWiringTest(unittest.TestCase):
    def test_endpoints_and_elements(self):
        # ルートは GET_ROUTES の表で持つ（キーの一致で配線を確認する）。
        for marker in ('"/stats": lambda', '"/usage/limits": _get_usage_limits,',
                       'id="usage-badge"', 'id="cfg-ostats"'):
            self.assertIn(marker, SOURCE)
        self.assertIn("def opencode_stats", SOURCE)
        self.assertIn("def opencode_usage_limits", SOURCE)
        self.assertIn("renderOpenCodeStatsBox", SOURCE)
        self.assertIn("loadUsageBadge", SOURCE)
        self.assertIn('"cost": session.get("cost")', SOURCE)
        self.assertIn('"tokens": session.get("tokens")', SOURCE)
        self.assertIn('"model": session.get("model")', SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class CostTest(unittest.TestCase):
    def test_sum_and_title(self):
        script = (extract("formatCount") + extract("formatMoney")
                  + extract("sumCost") + extract("costTitle") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("sum", sumCost([{ cost: 1.5 }, { cost: 0.25 }, {}, { cost: null }]), 1.75);
check("sum-empty", sumCost(null), 0);
check("title", costTitle({ cost: 0.5, tokens: { input: 1000, output: 200 }, model: { providerID: "p", id: "m" } }),
  "コスト $0.50 · トークン 入力 1,000 / 出力 200 · モデル p/m");
check("title-empty", costTitle({}), "");
console.log("cost OK");
''')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("cost OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
