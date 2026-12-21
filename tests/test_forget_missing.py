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
        db.forget_session.assert_called_once_with(SID)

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


if __name__ == "__main__":
    unittest.main()
