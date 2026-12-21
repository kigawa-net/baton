import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
_loader = importlib.machinery.SourceFileLoader("baton_erreta_mod", str(ROOT / "baton"))
_spec = importlib.util.spec_from_loader("baton_erreta_mod", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
mod._limit_state = {"providers": {}, "models": {}}
mod._avoid_until = {}
mod.AUTO_RETURN.clear()
mod._limit_cache = {"at": 0.0, "limits": None}

NESTED = (
    '{"error":{"message":"The request body did not arrive in time.",'
    '"type":"invalid_request_error","code":"invalid_request","param":null}}'
)


class CleanErrorTextTest(unittest.TestCase):
    def test_nested_json_is_flattened(self):
        self.assertEqual(mod.clean_error_text(NESTED),
                         "The request body did not arrive in time.")

    def test_double_nested(self):
        import json
        double = json.dumps({"error": {"message": NESTED}})
        self.assertEqual(mod.clean_error_text(double),
                         "The request body did not arrive in time.")

    def test_plain_text_kept(self):
        self.assertEqual(mod.clean_error_text("No balance"), "No balance")

    def test_empty(self):
        self.assertEqual(mod.clean_error_text(None), "")
        self.assertEqual(mod.clean_error_text(""), "")

    def test_broken_json_kept(self):
        self.assertEqual(mod.clean_error_text('{"error":'), '{"error":')


class ErrorHintTest(unittest.TestCase):
    def test_body_timeout_is_retryable(self):
        retryable, hint = mod.error_hint("The request body did not arrive in time.", 400)
        self.assertTrue(retryable)
        self.assertIn("再送", hint)

    def test_status_503(self):
        retryable, _ = mod.error_hint("upstream unavailable", 503)
        self.assertTrue(retryable)

    def test_quota_is_not_retryable(self):
        retryable, hint = mod.error_hint("No balance", 402)
        self.assertFalse(retryable)
        self.assertIn("残高", hint)

    def test_usage_limit_is_not_retryable(self):
        retryable, hint = mod.error_hint(
            "OpenCode Go usage limit reached (weekly, resets in 1d 10h).", 429)
        self.assertFalse(retryable)
        self.assertIn("利用上限", hint)

    def test_overloaded(self):
        retryable, _ = mod.error_hint("Provider is overloaded", 200)
        self.assertTrue(retryable)

    def test_unknown_429_has_no_retry(self):
        retryable, hint = mod.error_hint("something odd", 429)
        self.assertFalse(retryable)
        self.assertEqual(hint, "")


class ErrorEntryDisplayTest(unittest.TestCase):
    def test_nested_message_shown_clean(self):
        entry = mod.error_entry({
            "type": "idle", "id": "m1", "outcome": "failed",
            "error": {"type": "provider.invalid-request", "message": NESTED, "status": 400},
        })
        self.assertIn("The request body did not arrive in time.", entry["text"])
        self.assertNotIn('{"error"', entry["text"])
        self.assertTrue(entry["retryable"])
        self.assertIn("再送", entry["hint"])

    def test_quota_entry_not_retryable(self):
        entry = mod.error_entry({
            "type": "assistant", "id": "m2", "finish": "error", "content": [],
            "model": {"id": "mx"},
            "error": {"type": "provider.quota", "message": "No balance", "status": 402},
        })
        self.assertFalse(entry["retryable"])
        self.assertIn("残高", entry["hint"])
        self.assertEqual(entry["detail"], "No balance")


class RetryWiringTest(unittest.TestCase):
    def test_error_block_has_retry(self):
        self.assertIn("async function retryLastPrompt(errorMsg, button)", SOURCE)
        self.assertIn("if (message.role === \"error\" && (message.hint || message.retryable))", SOURCE)
        self.assertIn("btn.onclick = () => retryLastPrompt(message, btn);", SOURCE)
        # 再送は本文だけでなく、いま送信欄にある添付も一緒に送る（落とさない）。
        self.assertIn('files: lines($("files").value), urls: lines($("urls").value),', SOURCE)
        self.assertIn('"ui:retry": "失敗した入力の再送",', SOURCE)


if __name__ == "__main__":
    unittest.main()
