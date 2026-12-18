import builtins
import dis
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class RouteTableNameTest(unittest.TestCase):
    """ルートテーブルの handler が未定義の名前を参照していないこと。

    do_GET/do_POST の if/elif をルート表に置き換えた際に変数名が残り、
    実行時に NameError（name 'b' is not defined）が出た回帰を防ぐ。
    lambda の中で参照するグローバル名（LOAD_GLOBAL）が、モジュールの
    名前空間・組み込みのどちらにも無ければ失敗にする。
    """

    def _assert_all_names_defined(self, table_name):
        table = getattr(baton, table_name)
        allowed = set(vars(baton)) | set(dir(builtins))
        for path, handler in table.items():
            names = {ins.argval for ins in dis.get_instructions(handler.__code__)
                     if ins.opname.startswith("LOAD_GLOBAL")}
            missing = names - allowed
            self.assertEqual(set(), missing,
                             f"{table_name} {path}: 未定義の名前 {sorted(missing)}")

    def test_get_routes(self):
        self._assert_all_names_defined("GET_ROUTES")

    def test_post_routes(self):
        self._assert_all_names_defined("POST_ROUTES")


if __name__ == "__main__":
    unittest.main()
