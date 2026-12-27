"""生きている backend が Session not found(404)を返したら、キャッシュの残骸を消す。"""
import importlib.machinery
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_forget", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_forget", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)

SID = "ses_d6ad88a8effeYX4SwGMl992iHD"


class ForgetMissingTest(unittest.TestCase):
    def test_404_session_not_found_forgets(self):
        db = mock.Mock()
        err = baton.RelayError(f"OpenCode GET /api/session/{SID}/message が 404 を返しました: Session not found: {SID}", 404)
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertTrue(baton.forget_missing_session(SID, err))
        # 保存会話は残して gone に印を付ける（v0.10.562）。
        db.forget_session.assert_called_once_with(SID, keep_messages=True)

    def test_other_errors_are_ignored(self):
        db = mock.Mock()
        with mock.patch.object(baton, "mariadb", return_value=db):
            # 停止中・接続不可(503)は消さない
            self.assertFalse(baton.forget_missing_session(SID, baton.RelayError("停止中", 503)))
            # 404 でも別の理由なら消さない
            self.assertFalse(baton.forget_missing_session(SID, baton.RelayError("Location not found: /x", 404)))
            # セッション ID の形でないものは消さない
            self.assertFalse(baton.forget_missing_session("../x", baton.RelayError("Session not found", 404)))
        db.forget_session.assert_not_called()

    def test_db_failure_does_not_hide_the_404(self):
        db = mock.Mock()
        db.forget_session.side_effect = RuntimeError("db down")
        with mock.patch.object(baton, "mariadb", return_value=db):
            self.assertFalse(baton.forget_missing_session(SID, baton.RelayError("Session not found", 404)))

    def test_send_error_json_forgets_for_patch_path(self):
        # PATCH /sessions/<id> の 404 でも、キャッシュの残骸を消す
        h = baton.Handler.__new__(baton.Handler)
        h.path = f"/sessions/{SID}"
        h.command = "PATCH"
        err = baton.RelayError(f"OpenCode PATCH /api/session/{SID} が 404 を返しました: Session not found: {SID}", 404)
        with mock.patch.object(baton, "forget_missing_session") as fm, \
             mock.patch.object(baton.Handler, "send_payload"):
            h.send_error_json(err)
        fm.assert_called_once_with(SID, err)

    def test_send_error_json_ignores_other_status(self):
        h = baton.Handler.__new__(baton.Handler)
        h.path = f"/sessions/{SID}"
        h.command = "PATCH"
        with mock.patch.object(baton, "forget_missing_session") as fm, \
             mock.patch.object(baton.Handler, "send_payload"):
            h.send_error_json(baton.RelayError("停止中", 503))
        fm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
