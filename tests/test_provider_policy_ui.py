"""Web UI のプロバイダー方針（モデルダイアログの方針セクション）を検証する。

- 純粋関数（policyLabel / policyAllows / filterModelsByPolicy /
  policyPatchBody / policyProviderIds）を node で実行して確かめる
  （server の policy_label / policy_allows と文言・判定が一致すること）
- wiring（ダイアログの HTML、openModelDialog の取得、保存ボタン、
  送信欄の絞り込み）は SOURCE の文字列で確かめる
"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
BLOCK_START = "// --- provider policy (shared, testable) ---"
BLOCK_END = "// --- /provider policy ---"


def policy_block():
    return SOURCE[SOURCE.index(BLOCK_START) + len(BLOCK_START):
                  SOURCE.index(BLOCK_END)]


@unittest.skipUnless(shutil.which("node"), "node is required")
class PolicyJsTest(unittest.TestCase):
    def run_js(self, tail):
        script = policy_block() + tail
        result = subprocess.run(["node", "-e", script],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0,
                         result.stderr + result.stdout)

    def test_policy_label_matches_server(self):
        # server の policy_label と Discord の describe_policy と同じ文言。
        self.run_js(r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + ": got " + actual); process.exit(1); }
}
check("auto", policyLabel(null), "自動（プロバイダー・モデルは自動選択）");
check("auto2", policyLabel({mode: "auto"}), "自動（プロバイダー・モデルは自動選択）");
check("provider", policyLabel({mode: "provider-fixed", providerId: "anthropic"}),
      "プロバイダー固定: anthropic");
check("model", policyLabel({mode: "model-fixed", providerId: "a", modelId: "m"}),
      "モデル固定: a/m");
console.log("label OK");
''')

    def test_policy_allows(self):
        self.run_js(r'''
function check(name, actual, expected) {
  if (actual !== expected) { console.error(name + ": got " + actual); process.exit(1); }
}
check("auto-all", policyAllows(null, "x", "y"), true);
check("auto-all2", policyAllows({mode: "auto"}, "x", "y"), true);
const pf = {mode: "provider-fixed", providerId: "anthropic"};
check("pf-in", policyAllows(pf, "anthropic", "any"), true);
check("pf-out", policyAllows(pf, "go", "any"), false);
const mf = {mode: "model-fixed", providerId: "a", modelId: "m"};
check("mf-in", policyAllows(mf, "a", "m"), true);
check("mf-other-model", policyAllows(mf, "a", "other"), false);
check("mf-other-provider", policyAllows(mf, "b", "m"), false);
console.log("allows OK");
''')

    def test_filter_models(self):
        self.run_js(r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a !== e) { console.error(name + ": got " + a); process.exit(1); }
}
const models = [
  {providerID: "anthropic", id: "sonnet"},
  {providerID: "anthropic", id: "opus"},
  {providerID: "go", id: "gemini"},
];
check("auto-keeps-all", filterModelsByPolicy(models, null).length, 3);
check("auto-keeps-all2", filterModelsByPolicy(models, {mode: "auto"}).length, 3);
check("provider-fixed",
      filterModelsByPolicy(models, {mode: "provider-fixed", providerId: "anthropic"})
        .map((m) => m.id), ["sonnet", "opus"]);
check("model-fixed",
      filterModelsByPolicy(models, {mode: "model-fixed", providerId: "go", modelId: "gemini"})
        .map((m) => m.id), ["gemini"]);
check("model-fixed-no-match",
      filterModelsByPolicy(models, {mode: "model-fixed", providerId: "go", modelId: "nope"}),
      []);
check("null-models", filterModelsByPolicy(null, {mode: "auto"}), []);
console.log("filter OK");
''')

    def test_patch_body(self):
        self.run_js(r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a !== e) { console.error(name + ": got " + a); process.exit(1); }
}
check("auto", policyPatchBody({mode: "auto"}), {mode: "auto"});
check("provider", policyPatchBody({mode: "provider-fixed", providerId: "x"}),
      {mode: "provider-fixed", providerId: "x"});
check("model", policyPatchBody({mode: "model-fixed", providerId: "x", modelId: "y"}),
      {mode: "model-fixed", providerId: "x", modelId: "y"});
console.log("body OK");
''')

    def test_provider_ids_ordered_unique(self):
        self.run_js(r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a !== e) { console.error(name + ": got " + a); process.exit(1); }
}
const models = [
  {providerID: "b", id: "1"}, {providerID: "a", id: "2"},
  {providerID: "b", id: "3"}, {providerID: "", id: "4"}, {id: "5"},
];
check("order", policyProviderIds(models), ["b", "a"]);
check("null", policyProviderIds(null), []);
console.log("providers OK");
''')


class PolicyWiringTest(unittest.TestCase):
    def test_dialog_has_policy_controls(self):
        # モデルダイアログに方針セクションがあること
        start = SOURCE.index('<dialog id="model-dialog">')
        end = SOURCE.index("</dialog>", start)
        dialog = SOURCE[start:end]
        for element in ('id="policy-row"', 'id="policy-mode"',
                        'id="policy-provider"', 'id="policy-model"',
                        'id="policy-save"'):
            self.assertIn(element, dialog)
        self.assertIn('<option value="provider-fixed">プロバイダー固定</option>',
                      dialog)
        self.assertIn('<option value="model-fixed">モデル固定</option>', dialog)

    def test_open_dialog_fetches_policy(self):
        # openModelDialog が provider-policy を並列で取り、選択肢を絞る
        start = SOURCE.index("async function openModelDialog()")
        end = SOURCE.index("async function savePolicy()", start)
        body = SOURCE[start:end]
        self.assertIn('"/provider-policy"', body)
        self.assertIn("filterModelsByPolicy(models, dialogPolicy)", body)
        self.assertIn('$("policy-mode").value = dialogPolicy.mode', body)

    def test_save_policy_wired(self):
        self.assertIn('$("policy-save").onclick = savePolicy;', SOURCE)
        start = SOURCE.index("async function savePolicy()")
        end = SOURCE.index("async function clearLimitRecords()", start)
        body = SOURCE[start:end]
        self.assertIn('method: "PATCH"', body)
        self.assertIn("policyPatchBody(pending)", body)
        self.assertIn("providerPolicyCache[sid]", body)

    def test_composer_filtered_by_policy(self):
        # 送信欄のモデル一覧も方針で絞る（外を選んでも 409 で止まるため）
        start = SOURCE.index("async function syncComposerModel()")
        end = SOURCE.index("async function changeComposerModel()", start)
        body = SOURCE[start:end]
        self.assertIn("sessionPolicy(", body)
        self.assertIn("filterModelsByPolicy(models, policy)", body)

    def test_provider_change_refills_models(self):
        self.assertIn('$("policy-provider").onchange', SOURCE)
        self.assertIn("fillPolicyModels(dialogModels,", SOURCE)


if __name__ == "__main__":
    unittest.main()
