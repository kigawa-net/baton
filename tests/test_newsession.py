"""新規作成ダイアログ: 存在しないディレクトリなら作成を確認して再送する。"""

import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


class CreateDirectoryServerTest(unittest.TestCase):
    def test_helper_exists(self):
        self.assertIn("def create_directory(value):", SOURCE)
        self.assertIn('raise RelayError(f"作成できるのは {home} の配下だけです: {target}", 400)', SOURCE)

    def test_route_creates_only_when_flagged(self):
        self.assertIn("createDirectory", SOURCE)
        self.assertIn("directory = create_directory(raw_directory)", SOURCE)

    def test_missing_directory_error_is_recognized(self):
        # クライアントはこの文言で作成確認を出す。
        self.assertIn("directory が存在しません", SOURCE)
        self.assertIn("function isMissingDirectoryError(error)", SOURCE)


class CreateSessionClientTest(unittest.TestCase):
    def test_confirm_then_retry_with_flag(self):
        self.assertIn('!confirm("ディレクトリが存在しません。作成しますか？\\n" + directory)', SOURCE)
        self.assertIn("body.createDirectory = true;", SOURCE)
        self.assertIn('data = await api("/sessions", {method: "POST", body: JSON.stringify(body)});', SOURCE)

    def test_failure_keeps_dialog_open(self):
        # 失敗時はダイアログを閉じず、理由をステータスに出す。
        self.assertIn("} catch (error) { fail(error); }", SOURCE)
        idx_fail = SOURCE.index("async function createSession()")
        block = SOURCE[idx_fail:idx_fail + 2600]
        self.assertIn("document.getElementById(\"create-dialog\").close();", block)
        self.assertLess(block.index("create-dialog\").close()"), block.index("} catch (error) { fail(error); }"))

    def test_switches_even_when_list_lags(self):
        # 一覧が作成直後のセッションを返さないときも、作成直後のオブジェクトで
        # 開いて切り替える（selectSession は一覧に無いと黙って false を返す）。
        self.assertIn("function ensureSessionListed(item)", SOURCE)
        idx = SOURCE.index("async function createSession()")
        block = SOURCE[idx:idx + 2600]
        self.assertIn("ensureSessionListed(data.session);", block)
        self.assertIn("const opened = await selectSession(data.session.id);", block)
        self.assertIn("作成しましたが開けませんでした", block)
        # 一覧の取得が追いついていないときの保険であること。
        self.assertIn("state.allSessions = [item].concat(state.allSessions || []);", SOURCE)

    def test_does_not_wait_for_list_and_backends_before_opening(self):
        # 一覧の取り直し（停止中 backend の待ちで数秒）と /backends（並列の
        # 待ちで十数秒）を開く前に待つと、作成が固まったように見える。
        idx = SOURCE.index("async function createSession()")
        block = SOURCE[idx:idx + 3000]
        self.assertNotIn("await loadSessions(true);", block)
        self.assertNotIn("await refreshBackends();", block)
        self.assertLess(block.index("const opened = await selectSession(data.session.id);"),
                        block.index("loadSessions(true);"))
        self.assertLess(block.index("loadSessions(true);"),
                        block.index("refreshBackends();"))

    def test_created_status_survives_select_session(self):
        # selectSession が切り替え時にステータスを消すため、作成結果の一言を戻す。
        idx = SOURCE.index("async function createSession()")
        block = SOURCE[idx:idx + 3000]
        self.assertIn("const createdNote =", block)
        self.assertIn("setStatus(createdNote);", block)
        self.assertIn("const opened = await selectSession(data.session.id);", block)
        self.assertIn("if (opened && !statusText()) setStatus(createdNote);", block)


if __name__ == "__main__":
    unittest.main()
