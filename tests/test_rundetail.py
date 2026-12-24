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


def tool(name, status="running", executed=False, input=None, title="",
         start=0, end=0, error=None, output=None, metadata=None):
    state = {"status": status}
    if input is not None:
        state["input"] = input
    if title:
        state["title"] = title
    if start or end:
        state["time"] = {"start": start, "end": end}
    if error is not None:
        state["error"] = error
    if output is not None:
        state["output"] = output
    if metadata is not None:
        state["metadata"] = metadata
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

    def test_end_time_and_error_note(self):
        info = baton.tool_run_info(
            tool("bash", status="error", executed=True, input={"command": "make"},
                 start=1000, end=3500, error="exit status 2"), 0)
        self.assertEqual(info["start"], 1000)
        self.assertEqual(info["end"], 3500)
        self.assertEqual(info["note"], "exit status 2")
        ok = baton.tool_run_info(tool("bash", status="completed", executed=True,
                                      start=1, end=2), 0)
        self.assertEqual(ok["note"], "")


class ToolOutputTest(unittest.TestCase):
    def output(self, state):
        return baton.tool_output_summary(state)

    def test_shows_head_lines_and_remaining_count(self):
        self.assertEqual(self.output({"status": "completed", "output": "a\nb\nc\nd\ne"}),
                         "a\nb\nc\n…（残り 2 行）")

    def test_dict_and_metadata_output(self):
        self.assertEqual(self.output({"status": "completed", "output": {"stdout": "ok"}}),
                         "ok")
        self.assertEqual(self.output({"status": "completed", "output": {},
                                      "metadata": {"output": "meta"}}), "meta")

    def test_long_line_and_ansi_are_cleaned(self):
        line = "\x1b[31m" + "x" * 400 + "\x1b[0m"
        out = self.output({"status": "completed", "output": line})
        self.assertNotIn("\x1b", out)
        self.assertLessEqual(len(out), baton.RUN_OUTPUT_LIMIT)
        self.assertTrue(out.endswith("…"))
        self.assertEqual(self.output({"status": "completed", "output": "\n\n  \n"}), "")

    def test_skips_running_and_failed(self):
        self.assertEqual(self.output({"status": "running", "output": "x"}), "")
        self.assertEqual(self.output({"status": "pending", "output": "x"}), "")
        self.assertEqual(self.output({"status": "error", "output": "x"}), "")
        self.assertEqual(self.output({}), "")

    def test_keeps_indentation(self):
        self.assertEqual(self.output({"status": "completed", "output": "  a\n\tb"}),
                         "  a\n    b")

    def test_info_includes_output(self):
        info = baton.tool_run_info(
            tool("bash", status="completed", executed=True, output={"output": "done"}))
        self.assertEqual(info["output"], "done")


class RecentStepsTest(unittest.TestCase):
    def test_only_current_turn_and_oldest_first(self):
        messages = [
            {"type": "assistant", "content": [tool("read", input={"filePath": "old.py"})]},
            {"type": "user", "text": "直して"},
            {"type": "assistant", "content": [tool("edit", input={"filePath": "a.py"})]},
            {"type": "assistant", "content": [tool("bash", input={"command": "pytest"})]},
        ]
        steps = baton.recent_tool_steps(messages)
        self.assertEqual([s["name"] for s in steps], ["edit", "bash"])
        self.assertEqual(steps[0]["detail"], "a.py")
        self.assertEqual(steps[1]["detail"], "pytest")

    def test_question_is_skipped(self):
        messages = [
            {"type": "user", "text": "q"},
            {"type": "assistant", "content": [tool("bash", input={"command": "ls"})]},
            {"type": "assistant", "content": [tool("question", input={"questions": []})]},
        ]
        steps = baton.recent_tool_steps(messages)
        self.assertEqual([s["name"] for s in steps], ["bash"])

    def test_caps_to_limit(self):
        content = [tool("bash", input={"command": "cmd%d" % i}) for i in range(20)]
        steps = baton.recent_tool_steps([{"type": "user", "text": "go"},
                                         {"type": "assistant", "content": content}])
        self.assertEqual(len(steps), baton.RUN_STEPS_LIMIT)
        self.assertEqual(steps[0]["detail"], "cmd8")
        self.assertEqual(steps[-1]["detail"], "cmd19")

    def test_empty(self):
        self.assertEqual(baton.recent_tool_steps([]), [])
        self.assertEqual(baton.recent_tool_steps(None), [])


class ListMessagesRunTest(unittest.TestCase):
    def setUp(self):
        baton._MESSAGES_FULL_AT.clear()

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
        # OpenCode の /message は新しい順に返す（baton 側で反転する）。
        messages = [{"type": "assistant", "id": "m1",
                     "content": [
                         tool("read", status="completed", executed=True,
                              input={"filePath": "a.py"}, output={"content": "hello"}),
                         tool("bash", input={"command": "npm test"})]},
                    {"type": "user", "id": "u1", "text": "go"}]
        data = self.run_list({"ses_1"}, messages)
        self.assertTrue(data["running"])
        self.assertEqual(data["run"]["name"], "bash")
        self.assertEqual(data["run"]["detail"], "npm test")
        self.assertEqual([s["name"] for s in data["steps"]], ["read", "bash"])
        self.assertEqual(data["steps"][0]["output"], "hello")

    def test_run_is_null_when_idle(self):
        # 終了済みでツールが running のまま残っていても詳細（run）は出さない。
        # ただし steps は実行後も残す。実行が終わっても裏側の動作を
        # 確認できるようにするため（表示側で薄い記録バーに出す）。
        messages = [{"type": "assistant", "id": "m1",
                     "content": [tool("bash", status="completed", executed=True,
                                      input={"command": "npm test"},
                                      output={"content": "3 passed"})]}]
        data = self.run_list(set(), messages)
        self.assertFalse(data["running"])
        self.assertIsNone(data["run"])
        self.assertEqual([s["name"] for s in data["steps"]], ["bash"])
        self.assertEqual(data["steps"][0]["output"], "3 passed")


class RunningDetailSourceTest(unittest.TestCase):
    def test_bar_has_toggle(self):
        self.assertIn('detailBtn.textContent = open ? "詳細 ▴" : "詳細 ▾";', SOURCE)
        self.assertIn('detailBtn.setAttribute("aria-expanded", open ? "true" : "false");', SOURCE)
        self.assertIn('localStorage.setItem("baton-rundetail"', SOURCE)

    def test_detail_is_repainted_on_poll(self):
        self.assertIn("state.run = data.run || null;", SOURCE)
        self.assertIn("paintRunningDetail();", SOURCE)
        self.assertIn("function runningDetailRows(", SOURCE)

    def test_steps_are_carried_and_painted(self):
        self.assertIn("state.steps = Array.isArray(data.steps) ? data.steps : [];", SOURCE)
        self.assertIn("steps: Array.isArray(data.steps) ? data.steps : [],", SOURCE)
        self.assertIn("function appendRunningSteps(", SOURCE)
        self.assertIn('head.textContent = "最近の動作"', SOURCE)

    def test_step_output_is_painted(self):
        self.assertIn("out.className = \"dout\";", SOURCE)
        self.assertIn("out.textContent = step.output;", SOURCE)
        self.assertIn('"output": tool_output_summary(state),', SOURCE)

    def test_last_run_bar_is_kept_after_finish(self):
        # 実行が終わってもバーを薄く残し、裏側の動作を後から確認できる。
        self.assertIn('items.push({key: "__running", sig: "last", done: true});', SOURCE)
        self.assertIn('el.className = "running" + (done ? " done" : "");', SOURCE)
        self.assertIn("直近の実行の記録", SOURCE)
        # 停止ボタンは実行中だけ出す（起動待ち・記録表示では出さない）。
        # 記録表示では点滅を止めて薄くする。
        self.assertIn("if (!done && !item.wake) {", SOURCE)
        self.assertIn(".running.done .runtext::before { animation:none;", SOURCE)

    def test_limits_match_server(self):
        self.assertEqual(baton.RUN_STEPS_LIMIT, 12)
        self.assertIn("const RUN_STEPS_DISPLAY = 12;", SOURCE)

    def test_no_plugin_escapes(self):
        # 中身は textContent で入れる（ツール名・コマンドを HTML として解釈しない）。
        self.assertIn("v.textContent = value;", SOURCE)
        self.assertIn("body.textContent = runStepLine(step, now);", SOURCE)


if __name__ == "__main__":
    unittest.main()
