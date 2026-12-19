import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    )
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


HARNESS = r'''
const renders = [];
const badges = [];
const box = { textContent: "" };
function $(id) { return id === "cfg-ostats" ? box : null; }
const state = { sessions: [{ id: "s1" }], usageLimits: { go: { rolling: { percent: 10 } } } };
function renderUsageBadge(limits) { badges.push(limits); }
function renderOpenCodeStatsBox(b, stats, limits, sessions) {
  renders.push({ stats, limits, sessions });
  b.textContent = "rendered:" + renders.length;
}
const pending = {};
function api(path) {
  return new Promise((resolve, reject) => { pending[path] = { resolve, reject }; });
}
function tick() { return new Promise((r) => setTimeout(r, 0)); }
function check(name, ok, detail) {
  if (!ok) { console.error("FAILED " + name + (detail === undefined ? "" : ": " + detail)); process.exit(1); }
}
'''


@unittest.skipUnless(shutil.which("node"), "node is required")
class OpenCodeStatsBoxTest(unittest.TestCase):
    def run_script(self, body):
        script = HARNESS + extract("renderOpenCodeStats") + body
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_stats_render_before_limits_arrives(self):
        # /usage/limits は OpenCode の集計中だと20秒近く塞がる。stats が
        # 来たら先に描画し、limits は届き次第で更新する。
        self.run_script(r'''
(async () => {
  const p = renderOpenCodeStats();
  check("loading", box.textContent === "集計中…", box.textContent);
  pending["/stats"].resolve({ stats: { sessions: 3 } });
  await tick(); await tick();
  check("renders once", renders.length === 1, renders.length);
  check("stats", renders[0].stats.sessions === 3);
  check("stale limits", renders[0].limits.go.rolling.percent === 10, JSON.stringify(renders[0].limits));
  check("box", box.textContent === "rendered:1", box.textContent);
  pending["/usage/limits"].resolve({ limits: { go: { rolling: { percent: 42 } } } });
  await tick(); await tick();
  check("rerender", renders.length === 2, renders.length);
  check("fresh limits", renders[1].limits.go.rolling.percent === 42);
  check("badge", badges.length === 1, badges.length);
  await p;
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
''')

    def test_limits_failure_keeps_stale_value(self):
        self.run_script(r'''
(async () => {
  const p = renderOpenCodeStats();
  pending["/stats"].resolve({ stats: { sessions: 3 } });
  await tick(); await tick();
  pending["/usage/limits"].reject(new Error("timeout"));
  await tick(); await tick();
  check("still one render", renders.length === 1, renders.length);
  check("stale limits kept", renders[0].limits.go.rolling.percent === 10);
  check("no badge churn", badges.length === 0, badges.length);
  await p;
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
''')

    def test_startup_does_not_wait_for_limits(self):
        # 起動時の loadUsageBadge を await すると、上限取得の遅延が
        # セッション一覧の初期化まで止める。
        self.assertNotIn("await safe(loadUsageBadge)", SOURCE)
        self.assertIn("safe(loadUsageBadge)", SOURCE)


@unittest.skipUnless(shutil.which("node"), "node is required")
class OpenCodeStatsStaleTest(unittest.TestCase):
    def run_script(self, body):
        script = HARNESS + extract("renderOpenCodeStats") + body
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_stale_stats_is_refetched_and_rerendered(self):
        # 古い統計を先に受け取ったら、裏の取り直しを待って描き直す
        # （開いた瞬間の古い数字が画面に残るのを防ぐ）。
        self.run_script(r'''
(async () => {
  const p = renderOpenCodeStats(0, 1);   // delayMs=1 で取り直しを早める
  pending["/stats"].resolve({ stats: { sessions: 1 }, stale: true });
  await tick(); await tick();
  check("first render", renders.length === 1, renders.length);
  pending["/usage/limits"].resolve({ limits: { go: { rolling: { percent: 42 } } } });
  await tick(); await tick();
  check("limits rendered", renders.length === 2, renders.length);
  // 取り直しが走り、次の /stats を待つ。
  await new Promise((r) => setTimeout(r, 10));
  check("refetch requested", renders.length === 2, renders.length);
  pending["/stats"].resolve({ stats: { sessions: 9 }, stale: false });
  await tick(); await tick();
  check("rerendered", renders.length === 3, renders.length);
  check("fresh stats", renders[2].stats.sessions === 9, JSON.stringify(renders[2].stats));
  check("limits kept", renders[2].limits.go.rolling.percent === 42);
  await p;
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
''')

    def test_fresh_stats_does_not_refetch(self):
        self.run_script(r'''
(async () => {
  const p = renderOpenCodeStats(0, 1);
  pending["/stats"].resolve({ stats: { sessions: 3 }, stale: false });
  await tick(); await tick();
  pending["/usage/limits"].resolve({ limits: { go: { rolling: { percent: 42 } } } });
  await tick(); await tick();
  await new Promise((r) => setTimeout(r, 10));
  check("no extra render", renders.length === 2, renders.length);
  await p;
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
''')


if __name__ == "__main__":
    unittest.main()
