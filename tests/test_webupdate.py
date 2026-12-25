import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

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


class WebUpdateTest(unittest.TestCase):
    def test_index_html_version(self):
        html = baton.index_html()
        self.assertNotIn("__BATON_VERSION__", html)
        self.assertIn(f'const CLIENT_VERSION = "{baton.VERSION}"', html)
        self.assertIn('id="update-banner"', html)
        self.assertIn('id="update-now"', html)

    def test_init_ids_before_script(self):
        html = baton.index_html()
        head = html.split("<script>")[0]
        for element_id in [
            "new-title", "new-dir", "create", "create-cancel", "create-dialog",
            "token", "archived", "flat", "running", "sessions", "log", "text",
            "send", "status", "title", "meta", "backlist",
            "rename", "archive", "stop", "remove", "settings", "notify", "moremenu",
            "update-banner", "update-now", "update-msg", "health", "chips",
            "files", "urls", "clip",
            "schedbox", "sched-count", "schedules",
            "sched-detail", "sched-name", "sched-mode", "sched-enabled",
            "sched-cronrow", "sched-preset", "sched-cron", "sched-runat",
            "sched-target-view", "sched-text",
            "sched-save", "sched-run", "sched-del", "sched-close", "sched-status",
            "config-detail", "config-close",
            "cfg-host", "cfg-port", "cfg-directory", "cfg-token", "cfg-email",
            "cfg-cors", "cfg-repo", "cfg-auto", "cfg-interval", "cfg-usage", "usage-reset",
            "config-save", "config-restart", "config-status",
            "reserve-toggle", "reservebox", "reserve-mode", "reserve-target",
            "reserve-once-row", "reserve-when", "reserve-repeat-row",
            "reserve-preset", "reserve-cron", "reserve-save", "reserve-status",
            "upd-ver", "upd-check", "upd-status",
            "model-dialog", "model-current", "model-select", "model-cancel", "model-save",
            "model-sel", "model-menu", "terminal-menu",
        ]:
            self.assertIn(f'id="{element_id}"', head, element_id)

    def test_manual_update_check_lives_in_settings(self):
        # ui:upd-check は10日間で2回・直近6日間0回。常時見えるサイドバーから
        # 外し、設定の「自動アップデート」に置く（自動更新の状態表示は残す）。
        html = baton.index_html()
        side = html[html.index('<div class="tokenbox">'):html.index("</aside>")]
        self.assertNotIn('id="upd-check"', side)
        self.assertIn('id="upd-ver"', side)
        cfg = html[html.index('id="config-detail"'):html.index("</dialog>", html.index('id="config-detail"'))]
        self.assertIn('id="upd-check"', cfg)
        self.assertIn('id="cfg-upd-status"', cfg)
        self.assertIn('for (const id of ["upd-status", "cfg-upd-status"])', html)

    def test_dialog_hidden_when_closed(self):
        html = baton.index_html()
        self.assertIn("dialog#create-dialog:not([open])", html)

    def test_mobile_view_switch(self):
        html = baton.index_html()
        head = html.split("<script>")[0]
        self.assertIn('id="backlist"', head)
        self.assertIn("body.chat-open aside", head)
        self.assertIn("body.chat-open main", head)
        self.assertIn("#backlist { display:none; }", head)

    def test_mobile_terminal_refit(self):
        html = baton.index_html()
        self.assertIn('visualViewport.addEventListener("resize", refitTerminal)', html)
        self.assertIn("function refitTerminal()", html)
        self.assertIn("fontSize: termFontSize(isNarrowScreen())", html)

    def test_mobile_tap_targets(self):
        html = baton.index_html()
        head = html.split("<script>")[0]
        # 16px 未満だと iOS が入力時に自動ズームする。
        self.assertIn("input, textarea, select { font-size:16px; }", head)
        self.assertIn("button { min-height:40px; }", head)
        self.assertIn("header { flex-wrap:nowrap; gap:6px; padding:calc(6px + env(safe-area-inset-top))", head)
        self.assertIn(".actions { flex:none; justify-content:flex-end; gap:4px; flex-wrap:nowrap; }", head)
        # ヘッダーは1行に収め、モデル・ターミナルは狭幅では︙メニューへ移す。
        self.assertIn(".actions button { padding:5px 8px; font-size:13px; min-height:36px; }", head)
        self.assertIn(".actions #model, .actions #terminal { display:none; }", head)
        self.assertIn(".sendrow select { flex:none; max-width:170px; }", head)
        # 送信欄は折り返さず1行の横スクロールにして、会話の表示領域を保つ。
        self.assertIn(".sendrow { flex-wrap:nowrap; overflow-x:auto; justify-content:flex-start; scrollbar-width:none; }", head)
        self.assertIn(".composer .chips, .composer .attachtags { flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none; }", head)
        self.assertIn(".composer > textarea { grid-column:1; grid-row:1; min-width:0; min-height:44px; }", head)
        self.assertIn(".sendrow #advance { order:-3; min-height:38px; }", head)  # #mergesend は v0.10.498 で削除、order は v0.10.506 で入れ替え
        # 横長コンテンツとタッチ端末向けの調整
        self.assertIn(".log { padding:8px calc(8px + env(safe-area-inset-right)) 8px calc(8px + env(safe-area-inset-left)); }", head)
        self.assertIn(".md pre { padding:10px 12px; font-size:12px; }", head)
        self.assertIn(".md pre .copybtn, .md .mermaidbox .copybtn { opacity:1; }", head)
        # キーボード・セーフエリア対応
        self.assertIn("interactive-widget=resizes-content", head)
        self.assertIn("height:var(--app-height, 100dvh); }", head)
        self.assertIn("env(safe-area-inset-bottom)", head)
        self.assertIn("env(safe-area-inset-top)", head)
        self.assertIn('visualViewport.addEventListener("resize", apply)', html)
        self.assertIn("watchAppHeight(window);", html)
        self.assertIn("dialog[open] { max-height:90vh; max-height:90dvh; overflow:auto; }", head)
        self.assertIn("#filetext { font-size:16px; }", head)
        self.assertIn(".qfree input, .termbar #file-jump { font-size:16px; }", head)

    def test_initial_loading_placeholders(self):
        html = baton.index_html()
        head = html.split("<script>")[0]
        self.assertIn('<div id="sessions" class="sessions"><div class="empty">読込中…</div></div>', head)
        self.assertIn('<div id="log" class="log" role="region" aria-label="会話" tabindex="0"><div class="empty chat-empty"><div>セッションを選んでください</div>'
                      '<button type="button" class="primary empty-create">＋ セッションを作成</button></div></div>', head)


if __name__ == "__main__":
    unittest.main()
