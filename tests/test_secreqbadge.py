import importlib.machinery
import importlib.util
import pathlib
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_secreq", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_secreq", _loader)
baton = importlib.util.module_from_spec(_spec)
_loader.exec_module(baton)


def extract(name):
    pattern = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n")
    match = pattern.search(SOURCE)
    assert match, name
    return match.group(0)


class SecretReqBadgePacingTest(unittest.TestCase):
    """承認待ちバッジの取得頻度を緩め、上流参照を減らす。

    30秒周期 × 全backend（18接続先）の取得が全リクエストの6割
    （9時間で22512件・2026-12-17実測）で、サーバーのTTLも30秒のため
    ほぼ毎回上流を見ていた。"""

    def test_client_interval_is_60s(self):
        self.assertIn(
            "setInterval(() => { if (!document.hidden) refreshSecretRequestBadge(); }, 60000);",
            SOURCE)

    def test_server_ttl_matches_interval(self):
        self.assertEqual(baton.SECRET_REQ_CACHE_TTL, 60)

    def test_badge_fetches_backends_in_bounded_parallel(self):
        # 20接続先を直列で待つと20秒かかる。6件ずつ並列にして縮める。
        self.assertIn("start += 6", SOURCE)
        self.assertIn("Promise.all(chunk.map(async (name) =>", SOURCE)
        self.assertIn("const names = (first.backends || []).filter((name) => name !== first.backend);", SOURCE)
        # 新サーバーは全接続先を1回で返す（?all=1）。互換経路も残す。
        self.assertIn('api("/secret-requests?all=1")', SOURCE)
        self.assertIn("data.all && Array.isArray(data.requests)", SOURCE)

    def test_all_endpoint_backends_are_queried_in_parallel(self):
        script = extract("refreshSecretRequestBadge") + r'''
globalThis.secretRequestFetching = false;
globalThis.secretRequestsAll = [];
globalThis.secretRequestCount = 0;
globalThis.renderSecretRequestBadge = () => {};
globalThis.currentMessagesReady = () => false;
globalThis.renderMessages = () => {};
globalThis.state = { lastMessages: [] };
let calls = 0;
globalThis.api = async (path) => {
  calls += 1;
  if (path !== "/secret-requests?all=1") throw new Error("unexpected " + path);
  return {
    all: true, backend: "main", backends: ["main", "b"],
    requests: [{ name: "M", backend: "main" }, { name: "X", backend: "b" }],
  };
};
(async () => {
  await refreshSecretRequestBadge();
  if (calls !== 1) { console.error("calls=" + calls); process.exit(1); }
  if (secretRequestCount !== 2) { console.error("count=" + secretRequestCount); process.exit(1); }
  if (secretRequestsAll[1].backend !== "b") { console.error("backend"); process.exit(1); }
  if (secretRequestFetching !== false) { console.error("fetching"); process.exit(1); }
  console.log("sreqall OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sreqall OK", result.stdout)


@unittest.skipUnless(shutil.which("node"), "node is required")
class SecretReqBadgeFetchTest(unittest.TestCase):
    def test_fetches_in_parallel_and_keeps_order(self):
        script = extract("refreshSecretRequestBadge") + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
globalThis.secretRequestFetching = false;
globalThis.secretRequestsAll = [];
globalThis.secretRequestCount = 0;
globalThis.secretRequestKey = (r) => r.name;
globalThis.renderSecretRequestBadge = () => {};
globalThis.currentMessagesReady = () => false;
globalThis.renderMessages = () => {};
globalThis.state = { lastMessages: [] };
let active = 0;
let maxActive = 0;
const names = ["main", "a", "b", "c", "d", "e", "f", "g"];
globalThis.api = async (path) => {
  if (path === "/secret-requests?all=1") {
    return { backend: "main", backends: names, requests: [{ name: "M" }] };
  }
  active += 1;
  maxActive = Math.max(maxActive, active);
  await new Promise((r) => setTimeout(r, 10));
  active -= 1;
  const name = decodeURIComponent(path.split("backend=")[1]);
  if (name === "b") throw new Error("down");
  return { requests: [{ name: "R-" + name }] };
};
(async () => {
  await refreshSecretRequestBadge();
  check("maxActive", maxActive, 6);
  check("count", secretRequestCount, 7);
  check("order", secretRequestsAll.map((r) => r.name), ["M", "R-a", "R-c", "R-d", "R-e", "R-f", "R-g"]);
  check("backend", secretRequestsAll[1].backend, "a");
  check("fetching", secretRequestFetching, false);
  console.log("sreqbadge OK");
})().catch((e) => { console.error(e); process.exit(1); });
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sreqbadge OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
