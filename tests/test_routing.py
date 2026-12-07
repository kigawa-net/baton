import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

FAR = 9_999_999_999_999


class LimitDeadlineTest(unittest.TestCase):
    def setUp(self):
        self.orig = dict(baton._limit_state)
        baton._limit_state = {"providers": {}, "models": {}}

    def tearDown(self):
        baton._limit_state = self.orig

    def test_free_model_has_no_deadline(self):
        self.assertEqual(baton.limit_until("p1", "m1"), 0)
        self.assertEqual(baton.earliest_limit_reset(), 0)
        self.assertEqual(baton.format_until(0), "")

    def test_provider_deadline_applies_to_its_models(self):
        baton._limit_state["providers"]["p1"] = FAR
        self.assertTrue(baton.is_model_limited("p1", "m1"))
        self.assertEqual(baton.limit_until("p1", "m1"), FAR)
        self.assertEqual(baton.limit_until("p1"), FAR)
        self.assertEqual(baton.earliest_limit_reset(), FAR)

    def test_model_deadline_prefers_model_entry(self):
        baton._limit_state["providers"]["p1"] = FAR
        baton._limit_state["models"]["p1/m1"] = FAR - 1000
        self.assertEqual(baton.limit_until("p1", "m1"), FAR - 1000)
        self.assertEqual(baton.limit_until("p1", "other"), FAR)
        self.assertEqual(baton.earliest_limit_reset(), FAR - 1000)

    def test_earliest_reset_picks_minimum(self):
        baton._limit_state["providers"]["p1"] = FAR
        baton._limit_state["models"]["p2/m2"] = FAR - 5000
        self.assertEqual(baton.earliest_limit_reset(), FAR - 5000)

    def test_expired_entries_have_no_deadline(self):
        baton._limit_state["providers"]["p1"] = 1
        self.assertEqual(baton.limit_until("p1"), 0)
        self.assertEqual(baton.earliest_limit_reset(), 0)

    def test_format_until_is_readable(self):
        future = int(time.time() * 1000) + 3_600_000
        text = baton.format_until(future)
        self.assertRegex(text, r"^\d{1,2}/\d{1,2} \d{2}:\d{2}$")


class LimitedUntilFieldTest(unittest.TestCase):
    def setUp(self):
        self.orig_state = dict(baton._limit_state)
        self.orig_oc = baton.oc_request
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def test_list_models_carries_deadline(self):
        baton._limit_state["providers"]["p1"] = FAR

        def fake(method, path, body=None, timeout=120):
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"},
                                 {"providerID": "p2", "id": "m2"}]}
            if path == "/api/config":
                return []
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        out = baton.list_models()["models"]
        self.assertEqual(out[0]["limitedUntil"], FAR)
        self.assertNotIn("limitedUntil", out[1])

    def test_session_model_carries_deadline(self):
        baton._limit_state["models"]["p1/m1"] = FAR - 10
        baton.oc_request = lambda *a, **k: {"data": {
            "id": "ses_1", "model": {"providerID": "p1", "id": "m1"}}}
        out = baton.session_model("ses_1")
        self.assertEqual(out["model"]["limitedUntil"], FAR - 10)


class NoFallbackDeadlineTest(unittest.TestCase):
    def setUp(self):
        self.orig_oc = baton.oc_request
        self.orig_state = dict(baton._limit_state)
        self.orig_file = baton.MODELS_FILE
        baton._limit_state = {"providers": {}, "models": {}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        baton.MODELS_FILE = Path(tmp.name) / "models.json"
        self.addCleanup(setattr, baton, "MODELS_FILE", self.orig_file)
        self.addCleanup(setattr, baton, "oc_request", self.orig_oc)
        self.addCleanup(setattr, baton, "_limit_state", self.orig_state)

    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def test_no_fallback_error_names_earliest_reset(self):
        baton._limit_state["models"]["p1/m1"] = FAR

        def fake(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {}}
            if path.startswith("/api/session?"):
                return {"data": [{"id": "ses_1", "time": {"updated": 1}}]}
            if path == "/api/session/ses_1":
                return {"data": {"model": {"providerID": "p1", "id": "m1"}}}
            if path == "/api/model":
                return {"data": [{"providerID": "p1", "id": "m1"}]}
            if path == "/api/config":
                return []
            if path == "/api/session/ses_1/model":
                return {"data": {}}
            if path == "/api/session/ses_1/prompt":
                raise baton.RelayError("OpenCode POST が 429 を返しました: usage limit", 429)
            raise AssertionError(f"unexpected: {method} {path}")

        baton.oc_request = fake
        with self.assertRaises(baton.RelayError) as ctx:
            self.handler().prompt({"text": "hi", "sessionID": "ses_1"})
        # 切り替え先が無いときは、最も早い解除期限を添える。
        self.assertIn("解除", str(ctx.exception))


def extract(name):
    source = (ROOT / "baton").read_text(encoding="utf-8")
    match = re.compile(
        r"(?:async\s+)?function\s+" + re.escape(name) + r"\([\s\S]*?\n\}\n"
    ).search(source)
    assert match, name
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "node is required")
class SwitchedMessageJsTest(unittest.TestCase):
    def run_script(self, body):
        script = extract("limitResetText") + extract("switchedMessage") + body
        proc = subprocess.run(["node", "-e", script],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_no_switch_no_message(self):
        self.run_script(r'''
if (switchedMessage(null) !== "" || switchedMessage({}) !== "") { process.exit(1); }
console.log("ok");
''')

    def test_switch_without_deadline(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", retryAt: 0 });
if (text !== "利用上限のため p2/m2 に切り替えました。") {
  console.error(text); process.exit(1);
}
console.log("ok");
''')

    def test_switch_with_deadline(self):
        self.run_script(r'''
const text = switchedMessage({ from: "p1/m1", to: "p2/m2", retryAt: 1796600000000 });
if (!text.startsWith("利用上限のため p2/m2 に切り替えました。（p1/m1 は ")) {
  console.error(text); process.exit(1);
}
if (!text.endsWith(" に解除）")) { console.error(text); process.exit(1); }
console.log("ok");
''')

    def test_limited_option_shows_deadline(self):
        script = (extract("modelKey") + extract("modelPriceLabel")
                  + extract("limitResetText") + extract("fillModelSelect") + r'''
function el(tag) {
  return { tag, children: [], value: "", textContent: "", label: "", selected: false,
    disabled: false,
    appendChild(c) { this.children.push(c); return c; } };
}
globalThis.document = { createElement: (tag) => el(tag) };
const sel = el("select");
fillModelSelect(sel, [
  { providerID: "p1", id: "m1", name: "M1", price: 0, limited: true, limitedUntil: 1796600000000 },
  { providerID: "p1", id: "m2", name: "M2", price: 0 },
], {});
const opts = sel.children[1].children;
if (!opts[0].textContent.includes("上限中・") || !opts[0].textContent.includes("解除")) {
  console.error("deadline label failed: " + opts[0].textContent); process.exit(1);
}
if (opts[0].disabled !== true) { console.error("limited not disabled"); process.exit(1); }
if (opts[1].textContent !== "M2 · 無料") { console.error("normal option changed"); process.exit(1); }
console.log("ok");
''')
        proc = subprocess.run(["node", "-e", script],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
