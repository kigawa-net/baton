"""Discord 橋渡しのコマンド権限（allowedUserIDs / allowedRoleIDs）を検証する。

- どちらも空なら全員許可（既定。既存の挙動を変えない）
- userID 一致で許可／不一致で拒否
- ロール一致で許可（ID は文字列・整数のどちらでも同じ扱い）
- 両方設定したときはどちらかが一致すれば許可
- 壊れた設定（リスト以外）は1件として扱って詰まらせない
"""
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "discord_bridge_perm", str(ROOT / "baton-discord-bridge"))
bridge = importlib.util.module_from_spec(
    importlib.util.spec_from_loader("discord_bridge_perm", loader))
loader.exec_module(bridge)


class PermittedTest(unittest.TestCase):
    def test_empty_config_allows_everyone(self):
        for config in ({}, {"allowedUserIDs": [], "allowedRoleIDs": []},
                       {"allowedUserIDs": None}):
            self.assertTrue(bridge.permitted(config, 123456))
            self.assertTrue(bridge.permitted(config, 123456, [1, 2]))

    def test_non_dict_config_allows(self):
        self.assertTrue(bridge.permitted(None, 1))
        self.assertTrue(bridge.permitted("junk", 1))

    def test_user_allowlist(self):
        config = {"allowedUserIDs": ["111", "222"]}
        self.assertTrue(bridge.permitted(config, "111"))
        self.assertTrue(bridge.permitted(config, 222))  # 整数でも同じ
        self.assertFalse(bridge.permitted(config, "333"))
        self.assertFalse(bridge.permitted(config, 333, [999]))

    def test_role_allowlist(self):
        config = {"allowedRoleIDs": [999]}
        self.assertTrue(bridge.permitted(config, 1, [999]))
        self.assertTrue(bridge.permitted(config, 1, ["999", 1000]))
        self.assertFalse(bridge.permitted(config, 1, [1000]))
        self.assertFalse(bridge.permitted(config, 1))

    def test_either_match_wins(self):
        config = {"allowedUserIDs": ["111"], "allowedRoleIDs": [999]}
        self.assertTrue(bridge.permitted(config, "111", []))       # ユーザー一致
        self.assertTrue(bridge.permitted(config, "333", [999]))    # ロール一致
        self.assertFalse(bridge.permitted(config, "333", [1000]))  # どちらも不一致

    def test_single_id_as_string(self):
        # 書き間違えてリストでなく1件だけ書いても、その1件として扱う。
        config = {"allowedUserIDs": "111"}
        self.assertTrue(bridge.permitted(config, "111"))
        self.assertFalse(bridge.permitted(config, "222"))

    def test_garbage_values_treated_as_empty(self):
        # None / 空文字は「未設定」（全員許可）。壊れた中身で詰まらせない。
        self.assertTrue(bridge.permitted(
            {"allowedUserIDs": None, "allowedRoleIDs": ""}, 1))
        self.assertFalse(bridge.permitted({"allowedUserIDs": [None]}, 1))

    def test_default_config_allows(self):
        self.assertEqual(bridge.DEFAULT_CONFIG["allowedUserIDs"], [])
        self.assertEqual(bridge.DEFAULT_CONFIG["allowedRoleIDs"], [])
        self.assertTrue(bridge.permitted(bridge.DEFAULT_CONFIG, 1))


class ParseCommandUntouchedTest(unittest.TestCase):
    def test_commands_still_parse(self):
        # 権限の追加でコマンド解析が変わっていないこと。
        self.assertEqual(bridge.parse_command("/baton status"), ("status", ""))
        self.assertEqual(bridge.parse_command("/baton help"), ("help", ""))
        self.assertIsNone(bridge.parse_command("hello"))


if __name__ == "__main__":
    unittest.main()
