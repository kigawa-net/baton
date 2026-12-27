import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def load_module():
    loader = importlib.machinery.SourceFileLoader("baton_report_mod", str(ROOT / "baton"))
    spec = importlib.util.spec_from_loader("baton_report_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


class ReportWiringTest(unittest.TestCase):
    def test_route_is_served_next_to_index(self):
        # /report は / の隣。OIDC のときは同じくログインへ回す。
        get = SOURCE[SOURCE.index("def do_GET"):SOURCE.index("if not self.authorized")]
        self.assertIn('path in ("/", "/report")', get)
        self.assertIn('if path == "/report":', get)
        self.assertIn("self.send_static(report_pack()", get)
        self.assertIn("def report_html():", SOURCE)
        self.assertIn("def report_pack():", SOURCE)

    def test_entry_points(self):
        # ヘッダーの ︙ メニューと設定の利用状況タブから開ける。
        menu = SOURCE[SOURCE.index('class="menuitems"'):]
        menu = menu[:menu.index("</details>")]
        self.assertIn('id="report"', menu)
        self.assertIn('href="/report"', SOURCE)
        self.assertIn('$("report").onclick = () => {', SOURCE)
        self.assertIn('location.href = "/report";', SOURCE)
        self.assertIn('"ui:report": "統計レポート"', SOURCE)

    def test_report_markers(self):
        mod = load_module()
        html = mod.report_html()
        for marker in (
            '<a class="back" href="/">',
            'id="rp-cards"',
            'id="rp-mix"',
            'id="rp-activity"',
            'id="rp-models"',
            'id="rp-tools"',
            'id="rp-limits"',
            'id="rp-topsessions"',
            'id="rp-projcost"',
            '"/stats"',
            '"/usage/limits"',
            '"/sessions?limit=50"',
        ):
            self.assertIn(marker, html)
        self.assertNotIn("__BATON_VERSION__", html)
        self.assertIn('const CLIENT_VERSION = "' + mod.VERSION + '"', html)

    def test_report_pack_is_gzipped_and_etagged(self):
        mod = load_module()
        pack = mod.report_pack()
        self.assertTrue(pack["gz"])
        self.assertTrue(pack["etag"].startswith('W/"'))
        self.assertEqual(pack["raw"], mod.report_html().encode("utf-8"))

    def test_shared_format_helpers_match_index(self):
        # 書式化は本体のシェルと同じ実装。文面がずれていないか確かめる。
        for name in ("formatCount", "formatMoney", "limitResetText"):
            copies = re.findall(
                r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n",
                SOURCE)
            self.assertEqual(len(copies), 2, name)
            self.assertEqual(len(set(copies)), 1, name + " の実装が本体とレポートで違う")
        labels = re.findall(r"const LIMIT_LABELS = [^\n]*\n", SOURCE)
        self.assertEqual(len(labels), 2)
        self.assertEqual(len(set(labels)), 1)


@unittest.skipUnless(shutil.which("node"), "node is required")
class ReportScriptTest(unittest.TestCase):
    def test_inline_script_parses(self):
        mod = load_module()
        html = mod.report_html()
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.js"
            path.write_text(scripts[0], encoding="utf-8")
            result = subprocess.run(["node", "--check", str(path)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_helpers(self):
        script = (
            extract("reportTokens") + extract("reportModels") + extract("reportDays")
            + extract("reportTools") + extract("reportProjects") + extract("reportTopSessions")
            + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const info = reportTokens({ input: 300, output: 100, reasoning: 100, cache: { read: 500 } });
check("mix-values", info.rows.map(r => r.value), [300, 100, 100, 500]);
check("mix-percent", info.rows.map(r => r.percent), [30, 10, 10, 50]);
check("mix-total", info.total, 1000);
check("mix-empty", reportTokens(null).total, 0);
const models = reportModels({ models: [
  { model: { providerID: "p", id: "small" }, steps: 2, tokens: { input: 10, output: 5, reasoning: 1, cache: { read: 7 } }, cost: 0.5 },
  { model: { id: "big" }, steps: 3, tokens: { input: 100, output: 20, reasoning: 0, cache: { read: 9 } }, cost: 1.25 },
] });
check("models-order", models.map(m => m.name), ["big", "p/small"]);
check("models-values", [models[0].steps, models[0].input, models[0].cache, models[0].cost], [3, 100, 9, 1.25]);
check("days", reportDays([{date:"2026-12-01",steps:0},{date:"2026-12-02",steps:10},{date:"2026-12-03",steps:5}], 2), [
  {date:"2026-12-02", steps:10, pct:100, zero:false},
  {date:"2026-12-03", steps:5, pct:50, zero:false},
]);
check("days-empty", reportDays(null, 14), []);
check("tools", reportTools({calls: 200, succeeded: 195, failed: 3, unfinished: 2}), {calls:200, succeeded:195, failed:3, unfinished:2, percent:97.5});
check("tools-empty", reportTools(null).percent, 0);
check("projects", reportProjects([
  {directory:"/a/b/c", cost:1}, {directory:"/a/b/c", cost:0.5}, {directory:"/x/y", cost:0.004}, {directory:"/z", cost:2}, {cost:5},
], 2), [{dir:"/z", cost:2}, {dir:"/a/b/c", cost:1.5}]);
check("tops", reportTopSessions([
  {id:"s1", cost:0.004}, {id:"s2", cost:2}, {id:"s3", cost:1}, {id:"s4", cost:0.5},
], 2).map(s => s.id), ["s2", "s3"]);
console.log("report functions OK");
''')
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("report functions OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
