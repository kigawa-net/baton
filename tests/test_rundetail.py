import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}

SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


def tool(name, status="running", executed=False, input=None, title=""):
    state = {"status": status}
    if input is not None:
        state["input"] = input
    if title:
        state["title"] = title
    return {"type": "tool", "id": "call_" + name, "name": name,
            "executed": executed, "state": state}


class RunningToolInfoTest(unittest.TestCase):
    def test_prefers_running_tool(self):
        messages = [
            {"type": "assistant", "content": [
                tool("read", status="completed", executed=True, input={"filePath": "a.py"})]},
            {"type": "assistant", "content": [
                tool("bash", input={"command": "npm test -- --watch"})]},
        ]
        info = baton.running_tool_info(messages)
        self.assertEqual(info["name"], "bash")
        self.assertTrue(info["running"])
        self.assertEqual(info["detail"], "npm test -- --watch")

    def test_falls_back_to_latest_tool(self):
        # モデルの返答待ちなどで動いているツールが無いときは直近のツールを出す。
        messages = [
            {"type": "assistant", "content": [
                tool("bash", status="completed", executed=True, input={"command": "ls"})]},
            {"type": "assistant", "content": [tool("read", status="completed", executed=True,
                                                   input={"filePath": "b.py"})]},
        ]
        info = baton.running_tool_info(messages)
        self.assertEqual(info["name"], "read")
        self.assertFalse(info["running"])
        self.assertEqual(info["detail"], "b.py")

    def test_ignores_question_and_garbage(self):
        messages = [
            {"type": "assistant", "content": [tool("bash", input={"command": "make"})]},
            {"type": "assistant", "content": [tool("question", input={"questions": []})]},
            {"type": "assistant", "content": [{"type": "text", "text": "hi"}]},
            "not a message",
        ]
        info = baton.running_tool_info(messages)
        self.assertEqual(info["name"], "bash")
        self.assertIsNone(baton.running_tool_info([]))
        self.assertIsNone(baton.running_tool_info(None))
        self.assertIsNone(baton.tool_run_info({"type": "text"}, 0))
        self.assertIsNone(baton.tool_run_info(tool(""), 0))

    def test_detail_is_one_line_and_clipped(self):
        info = baton.tool_run_info(
            tool("bash", input={"command": "a\nb   c"}), 0)
        self.assertEqual(info["detail"], "a b c")
        long = baton.tool_run_info(tool("bash", input={"command": "x" * 500}), 0)
        self.assertLessEqual(len(long["detail"]), baton.RUN_DETAIL_LIMIT)
        self.assertTrue(long["detail"].endswith("…"))

    def test_string_input_is_unwrapped(self):
        # 中断された呼び出し等では input 全体が JSON 文字列のまま残ることがある。
        info = baton.tool_run_info(tool("bash", input='{"command": "pytest -q"}'), 0)
        self.assertEqual(info["detail"], "pytest -q")
        plain = baton.tool_run_info(tool("bash", input="git status"), 0)
        self.assertEqual(plain["detail"], "git status")

    def test_title_is_fallback(self):
        info = baton.tool_run_info(tool("task", title="サブエージェントを実行中"), 0)
        self.assertEqual(info["detail"], "サブエージェントを実行中")


class ListMessagesRunTest(unittest.TestCase):
    def handler(self):
        handler = object.__new__(baton.Handler)
        handler.server = SimpleNamespace(directory="/tmp")
        return handler

    def run_list(self, active, messages):
        def fake_oc(method, path, body=None, timeout=120):
            if path == "/api/session/active":
                return {"data": {sid: {} for sid in active}}
            if "/message?" in path:
                return {"data": messages}
            raise AssertionError(f"unexpected: {method} {path}")

        handler = self.handler()
        orig = baton.oc_request
        baton.oc_request = fake_oc
        try:
            return handler.list_messages({"sessionID": ["ses_1"]})
        finally:
            baton.oc_request = orig

    def test_run_is_included_while_running(self):
        messages = [{"type": "assistant", "id": "m1",
                     "content": [tool("bash", input={"command": "npm test"})]}]
        data = self.run_list({"ses_1"}, messages)
        self.assertTrue(data["running"])
        self.assertEqual(data["run"]["name"], "bash")
        self.assertEqual(data["run"]["detail"], "npm test")

    def test_run_is_null_when_idle(self):
        # 終了済みでツールが running のまま残っていても詳細は出さない。
        messages = [{"type": "assistant", "id": "m1",
                     "content": [tool("bash", input={"command": "npm test"})]}]
        data = self.run_list(set(), messages)
        self.assertFalse(data["running"])
        self.assertIsNone(data["run"])


class RunningDetailSourceTest(unittest.TestCase):
    def test_bar_has_toggle(self):
        self.assertIn('detailBtn.textContent = open ? "詳細 ▴" : "詳細 ▾";', SOURCE)
        self.assertIn('detailBtn.setAttribute("aria-expanded", open ? "true" : "false");', SOURCE)
        self.assertIn('localStorage.setItem("baton-rundetail"', SOURCE)

    def test_detail_is_repainted_on_poll(self):
        self.assertIn("state.run = data.run || null;", SOURCE)
        self.assertIn("paintRunningDetail();", SOURCE)
        self.assertIn("function runningDetailRows(", SOURCE)

    def test_no_plugin_escapes(self):
        # 中身は textContent で入れる（ツール名・コマンドを HTML として解釈しない）。
        self.assertIn("v.textContent = value;", SOURCE)


if __name__ == "__main__":
    unittest.main()
