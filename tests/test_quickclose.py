import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class QuickCloseTest(unittest.TestCase):
    def test_quick_dialog_close_button(self):
        # タッチ端末でも閉じ方を迷わないよう、閉じるボタンを置く。
        self.assertIn('<button id="quick-close" class="secondary">閉じる</button>', SOURCE)
        # 操作方法がフッターに出ている（スマホでキー操作の存在が分からないため）。
        self.assertIn('<span class="muted">↑↓ 移動 · Enter 開く · Esc 閉じる</span>', SOURCE)
        self.assertIn('$("quick-close").onclick = () => document.getElementById("quick-dialog").close();', SOURCE)


class ConfigSaveLockTest(unittest.TestCase):
    def test_save_and_restart_not_double_run(self):
        idx = SOURCE.index("async function saveConfig(restart)")
        block = SOURCE[idx:idx + 1800]
        self.assertIn("if (state.configSaving) return;", block)
        self.assertIn("state.configSaving = true;", block)
        self.assertIn("btn.textContent = restart ? \"再起動中…\" : \"保存中…\";", block)
        self.assertIn("state.configSaving = false;", block)
        self.assertIn("configSaving: false", SOURCE)


if __name__ == "__main__":
    unittest.main()
