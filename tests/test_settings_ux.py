import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")


class SettingsUxTest(unittest.TestCase):
    def test_filter_inputs_exist(self):
        self.assertIn('id="cfg-projects-filter"', SOURCE)
        self.assertIn('id="cfg-accounts-filter"', SOURCE)
        self.assertIn('id="cfg-mcp-filter"', SOURCE)
        self.assertIn('id="cfg-secrets-filter"', SOURCE)

    def test_lazy_loading_per_tab(self):
        # 開いたタブだけ読み込む。初回表示を速くする。
        self.assertIn("const CONFIG_TABS =", SOURCE)
        self.assertIn("async function loadConfigBasic()", SOURCE)
        self.assertIn('if (name === "models" && !cfgLoaded.models)', SOURCE)
        self.assertIn('if (name === "accounts" && !cfgLoaded.accounts)', SOURCE)
        self.assertIn('if (name === "mcp" && !cfgLoaded.mcp)', SOURCE)
        self.assertIn('if (name === "usage" && !cfgLoaded.usage)', SOURCE)
        # openConfig は全タブを一括で読まない。
        idx = SOURCE.index("async function openConfig(")
        block = SOURCE[idx:idx + 600]
        self.assertNotIn("loadModelsPanel(), loadAccountsPanel()", block)
        self.assertIn("showConfigTab(initial)", block)

    def test_tab_persist_and_keyboard(self):
        self.assertIn("baton-config-tab", SOURCE)
        self.assertIn("ArrowRight", SOURCE)
        self.assertIn("ArrowLeft", SOURCE)
        self.assertIn('aria-selected', SOURCE)

    def test_settings_deeplink_and_jump_clears_filter(self):
        self.assertIn('params.get("settings")', SOURCE)
        self.assertIn("openConfig(settingsTab)", SOURCE)
        idx = SOURCE.index("async function openProjectSettings(id)")
        block = SOURCE[idx:idx + 600]
        self.assertIn('cfgFilters.projects = "";', block)

    def test_usage_header_not_misleading(self):
        self.assertNotIn("利用状況（この端末のみ）", SOURCE)


if __name__ == "__main__":
    unittest.main()
