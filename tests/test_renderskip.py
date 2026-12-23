import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
RENDER_START = "// --- render skip (shared, testable) ---"
RENDER_END = "// --- /render skip ---"
SORT_START = "// --- session sort (shared, testable) ---"
SORT_END = "// --- /session sort ---"


@unittest.skipUnless(shutil.which("node"), "node is required")
class RenderSkipTest(unittest.TestCase):
    def test_sigs(self):
        block = SOURCE[SOURCE.index(RENDER_START) + len(RENDER_START):SOURCE.index(RENDER_END)]
        script = "const DEFAULT_MESSAGE_LIMIT = 200;\n" + block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
const sessions = [{id: "s1", updated: 100, active: false, title: "T", archived: false, projectID: "p1", directory: "/d"}];
const projects = [{id: "p1", name: "P", directory: "/d"}];
const a = sessionsSig("s1", false, {}, sessions, projects, {});
const b = sessionsSig("s1", false, {}, sessions, projects, {});
check("stable", a === b, true);
check("current", sessionsSig("s9", false, {}, sessions, projects, {}) === a, false);
check("flat", sessionsSig("s1", true, {}, sessions, projects, {}) === a, false);
check("active", sessionsSig("s1", false, {}, [{id: "s1", updated: 100, active: true}], projects, {}) === a, false);
check("read", sessionsSig("s1", false, {}, sessions, projects, {s1: 200}) === a, false);
check("pendingver", sessionsSig("s1", false, {}, sessions, projects, {}, false, 1) === a, false);
check("pendingver-stable", sessionsSig("s1", false, {}, sessions, projects, {}, false, 0) === a, true);
check("unreadonly", sessionsSig("s1", false, {}, sessions, projects, {}, false, 0, false, true) === a, false);
check("snippets", sessionsSig("s1", false, {}, sessions, projects, {}, false, 0, false, false, false, {s1: "x"}) === a, false);
check("snippets-stable", sessionsSig("s1", false, {}, sessions, projects, {}, false, 0, false, false, false, {s1: "x"}) === sessionsSig("s1", false, {}, sessions, projects, {}, false, 0, false, false, false, {s1: "x"}), true);
const msgs = [{role: "user", id: "m1", text: "hi"}];
const c = messagesSig(msgs, false);
check("msame", messagesSig(msgs, false) === c, true);
check("mactive", messagesSig(msgs, true) === c, false);
check("mtext", messagesSig([{role: "user", id: "m1", text: "yo"}], false) === c, false);
check("mlimit", messagesSig(msgs, false, 200) === c, false);
const w = messageWindow(500, 200);
check("mw-cut", [w.start, w.count], [300, 200]);
const w2 = messageWindow(100, 200);
check("mw-all", [w2.start, w2.count], [0, 100]);
const w3 = messageWindow(0, 200);
check("mw-zero", [w3.start, w3.count], [0, 0]);
check("scroll-restore", messageScrollAction({ restoreTo: 100, stateOnly: true }), "restore");
check("scroll-jump", messageScrollAction({ jumpToBottom: true, stateOnly: false }), "jump");
check("scroll-jump-stateonly", messageScrollAction({ jumpToBottom: true, stateOnly: true }), "none");
check("scroll-follow", messageScrollAction({ atBottom: true, stateOnly: false }), "follow");
check("scroll-follow-stateonly", messageScrollAction({ atBottom: true, stateOnly: true }), "none");
check("scroll-empty", messageScrollAction({ empty: true, stateOnly: false }), "follow");
check("scroll-none", messageScrollAction({}), "none");
check("select-unread-bottom", selectScrollPlan(true, true, true), { restore: false, jump: true });
check("select-read-restore", selectScrollPlan(true, false, true), { restore: true, jump: false });
check("select-read-bottom", selectScrollPlan(true, false, false), { restore: false, jump: true });
check("select-same", selectScrollPlan(false, true, true), { restore: false, jump: false });
check("anchor-keep", anchorAdjust(220, 200, 20), 0);
check("anchor-up", anchorAdjust(120, 200, 20), -100);
check("anchor-down", anchorAdjust(300, 200, 20), 80);
check("reveal-visible", revealDelta(220, 260, 200, 600), 0);
check("reveal-above", revealDelta(100, 140, 200, 600), -108);
check("reveal-below", revealDelta(620, 660, 200, 600), 68);
check("reveal-pad", revealDelta(203, 243, 200, 600, 20), -17);
const cache = {};
cacheMessages(cache, "a", {at: 1}, 2);
cacheMessages(cache, "b", {at: 2}, 2);
cacheMessages(cache, "c", {at: 3}, 2);
check("cache-trim", Object.keys(cache).sort(), ["b", "c"]);
cacheMessages(cache, "b", {at: 4}, 2);
check("cache-touch", Object.keys(cache).sort(), ["b", "c"]);
check("cache-get", cachedMessages(cache, "b").at, 4);
check("cache-miss", cachedMessages(cache, "z"), null);
check("qpending", messagesSig([{role: "question", id: "q1", index: 0, text: "Q?", pending: true, options: [{}, {}]}], false) !== messagesSig([{role: "question", id: "q1", index: 0, text: "Q?", pending: false, options: [{}, {}]}], false), true);
check("qindex", messagesSig([{role: "question", id: "q1", index: 0, text: "Q?", pending: true, options: []}], false) !== messagesSig([{role: "question", id: "q1", index: 1, text: "Q?", pending: true, options: []}], false), true);
// per-message keys and sigs for incremental update
check("key-user", msgDivKey({role: "user", id: "m1"}), "user:m1:");
check("key-assistant", msgDivKey({role: "assistant", id: "m2"}), "assistant:m2:");
check("key-qgroup", msgDivKey({role: "question", id: "c1", index: 0}), "q:c1");
check("key-error", msgDivKey({role: "error", id: "e1"}), "error:e1:");
check("sig-text", msgDivSig({role: "user", id: "m1", text: "a"}) === msgDivSig({role: "user", id: "m1", text: "b"}), false);
check("sig-same", msgDivSig({role: "user", id: "m1", text: "a"}) === msgDivSig({role: "user", id: "m1", text: "a"}), true);
check("sig-pending", msgDivSig({role: "question", id: "q1", index: 0, text: "Q?", pending: true, options: []}) === msgDivSig({role: "question", id: "q1", index: 0, text: "Q?", pending: false, options: []}), false);
check("sig-group", msgDivSig(null, [{role: "question", id: "c1", index: 0, text: "Q1?", pending: true, options: [{label: "A"}]}, {role: "question", id: "c1", index: 1, text: "Q2?", pending: true, options: [{label: "B"}]}]) === msgDivSig(null, [{role: "question", id: "c1", index: 0, text: "Q1?", pending: false, options: [{label: "A"}]}, {role: "question", id: "c1", index: 1, text: "Q2?", pending: true, options: [{label: "B"}]}]), false);
console.log("renderskip OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("renderskip OK", result.stdout)

    def test_sort_ranks(self):
        block = SOURCE[SOURCE.index(SORT_START) + len(SORT_START):SOURCE.index(SORT_END)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("pending-top", sessionRank(true, false, false), 0);
check("pending-active-top", sessionRank(true, true, true), 0);
check("unread", sessionRank(false, true, false), 1);
check("read", sessionRank(false, false, false), 2);
check("active-bottom", sessionRank(false, false, true), 3);
check("active-unread-bottom", sessionRank(false, true, true), 3);
const sessions = [{id: "read"}, {id: "active"}, {id: "pending"}, {id: "unread"}];
const flags = {read: {}, unread: {unread: true}, active: {active: true}, pending: {pending: true, unread: true, active: true}};
const sorted = sortSessionsVisible(sessions, (s) => flags[s.id]).map((s) => s.id);
check("order", sorted, ["pending", "unread", "read", "active"]);
check("no-mutate", sessions.map((s) => s.id), ["read", "active", "pending", "unread"]);
const sticky = [{id: "a"}, {id: "b"}, {id: "c"}];
const stickyFlags = {a: {unread: true}, b: {}, c: {unread: true}};
check("sticky-unread-order", sortSessionsVisible(sticky, (s) => stickyFlags[s.id]).map((s) => s.id), ["a", "c", "b"]);
console.log("sortrank OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sortrank OK", result.stdout)


class CollapsedGroupWiringTest(unittest.TestCase):
    def test_reveal_expands_collapsed_groups(self):
        # 選んだ行が畳んだプロジェクトの中なら、開いて見えるようにする（回答待ち・予定ジャンプ）。
        self.assertIn('const collapsed = !flat && group.id !== "__other"', SOURCE)
        self.assertIn("選択したセッションが折りたたまれたプロジェクト内なら", SOURCE)


class MessageWindowWiringTest(unittest.TestCase):
    def test_window_render(self):
        self.assertIn("function messageWindow", SOURCE)
        self.assertIn("function showOlderMessages", SOURCE)
        self.assertIn('"__older"', SOURCE)
        # 件数はセッションごとに記憶し、切り替えでリセットしない（位置ずれの防止）。
        self.assertIn("state.messageLimit = state.logLimit[session.id] || DEFAULT_MESSAGE_LIMIT;", SOURCE)
        self.assertIn("state.logLimit[state.current.id] = state.messageLimit;", SOURCE)
        self.assertIn("以前の発言を表示", SOURCE)


class SessionListScrollWiringTest(unittest.TestCase):
    def test_list_does_not_scroll_on_its_own(self):
        # 一覧は再描画時に scrollTop を保つだけで、選択中の行へ自動スクロールしない。
        self.assertIn("box.scrollTop = scrollTop;", SOURCE)
        self.assertNotIn("scrollToCurrent", SOURCE)
        self.assertNotIn("currentEl", SOURCE)

    def test_visible_row_is_anchored_across_rerenders(self):
        # 上の内容の高さが変わっても、見えている先頭の行が動かないよう補正する。
        self.assertIn("function anchorAdjust(rowTop, containerTop, offset)", SOURCE)
        self.assertIn("function listAnchor(box)", SOURCE)
        self.assertIn("function applyListAnchor(box, anchor)", SOURCE)
        self.assertIn("const anchor = listScrollAnchor(box, state.revealOnRender);", SOURCE)
        self.assertIn("applyListAnchor(box, anchor);", SOURCE)
        self.assertIn('row.dataset.key = "s:" + session.id;', SOURCE)
        self.assertIn('header.dataset.key = "g:" + group.id;', SOURCE)

    def test_explicit_actions_reveal_the_selected_row(self):
        # 回答待ちジャンプ・予定ジャンプは、選んだ行を見える位置へ動かす。
        self.assertIn("function revealDelta(rowTop, rowBottom, boxTop, boxBottom, pad)", SOURCE)
        self.assertIn("function revealRow(box, sessionId)", SOURCE)
        self.assertIn("state.revealOnRender = session.id;", SOURCE)
        self.assertIn("selectSession(target.id, {reveal: true});", SOURCE)
        self.assertIn("selectSession(sessionID, {reveal: true});", SOURCE)


class UnreadFilterWiringTest(unittest.TestCase):
    def test_unread_filter(self):
        self.assertIn('id="unread"', SOURCE)
        self.assertIn("function isUnreadOnly", SOURCE)
        self.assertIn("function setUnreadOnly", SOURCE)
        self.assertIn('"baton-unread"', SOURCE)
        self.assertIn('"ui:unread"', SOURCE)
        self.assertIn("未読のセッションはありません", SOURCE)


class ScrollMemoryWiringTest(unittest.TestCase):
    def test_scroll_memory(self):
        self.assertIn("function saveLogScroll", SOURCE)
        self.assertIn("logScroll: {}", SOURCE)
        self.assertIn("const plan = selectScrollPlan(changed, wasUnread, state.logScroll[session.id] != null);", SOURCE)
        self.assertIn("state.jumpToBottom = plan.jump;", SOURCE)
        self.assertIn("log.scrollTop = restoreTo;", SOURCE)
        self.assertIn("saveLogScroll();", SOURCE)


class HiddenLogGuardTest(unittest.TestCase):
    """チャット本文が非表示（ファイル/ターミナル/一覧）の間のスクロール事故を防ぐ。"""

    def test_log_visible_helper(self):
        self.assertIn("function logVisible()", SOURCE)
        self.assertIn("return !!log && log.clientHeight > 0 && log.style.display !== \"none\";", SOURCE)

    def test_save_log_scroll_skips_when_hidden(self):
        # 非表示は高さ0で最下部と誤判定し、記憶した位置を消さない。
        self.assertIn("function saveLogScroll", SOURCE)
        self.assertIn("if (!logVisible()) return;", SOURCE)

    def test_render_does_not_consume_pending_when_hidden(self):
        self.assertIn("const hidden = !logVisible();", SOURCE)
        self.assertIn("if (logVisible()) state.jumpToBottom = false;", SOURCE)
        self.assertIn("// 非表示中は scrollTop を触らない。復元・追従・初回復元の指示はそのまま残す。", SOURCE)
        self.assertIn("if (!state.scrollRestored && !hidden) {", SOURCE)

    def test_pending_scroll_reapplied_when_shown(self):
        self.assertIn("function applyPendingLogScroll()", SOURCE)
        # 表示に戻る経路すべてで再適用する。
        self.assertIn("  if (on) applyPendingLogScroll();", SOURCE)  # setChatOpen(true)
        self.assertIn("  if (!show) applyPendingLogScroll();", SOURCE)  # ターミナルを閉じた
        self.assertEqual(SOURCE.count("  applyPendingLogScroll();"), 2)  # closeFiles / closeTerminal

    def test_saved_before_hiding_log(self):
        # パネルを開いて隠す直前と、スクロールのたびに位置を記憶する。
        self.assertIn("if (show) saveLogScroll();", SOURCE)
        self.assertEqual(SOURCE.count("if (show) saveLogScroll();"), 2)  # toggleFiles / toggleTerminal
        self.assertIn("    saveLogScroll();\n    $(\"filebox\").style.display = \"\";", SOURCE)  # openChatPath
        self.assertIn(
            'noteLogScroll($("log").scrollTop);',
            SOURCE,
        )

    def test_logtop_saved_only_when_visible(self):
        # 非表示時に 0 を保存すると再読込でトップへ飛ぶ。
        self.assertEqual(
            SOURCE.count('if (logVisible()) { try { sessionStorage.setItem("baton-logtop"'),
            2,
        )


class MessageLimitMemoryTest(unittest.TestCase):
    def test_limit_kept_per_session(self):
        # 「以前の発言を表示」で増やした件数が切り替えで消え、復元位置が別の発言を指す。
        self.assertIn("logLimit: {},", SOURCE)
        self.assertIn("state.messageLimit = state.logLimit[session.id] || DEFAULT_MESSAGE_LIMIT;", SOURCE)
        self.assertIn('if (state.current) state.logLimit[state.current.id] = state.messageLimit;', SOURCE)


class NoAutoScrollOnStateChangeTest(unittest.TestCase):
    def test_state_only_render_does_not_scroll(self):
        self.assertIn("function messagesContentSig(messages)", SOURCE)
        self.assertIn("const stateOnly = state.messagesContentSig === contentSig;", SOURCE)
        self.assertIn("function messageScrollAction", SOURCE)
        self.assertIn("const AT_BOTTOM_PX = 8;", SOURCE)
        self.assertIn("状態（実行中/完了など）だけが変わった再描画では位置を動かさない", SOURCE)
        self.assertIn("state.jumpToBottom = true;", SOURCE)


class UnreadScrollTest(unittest.TestCase):
    def test_unread_selection_shows_latest_not_up(self):
        # 未読セッションは過去（上）に戻さず、最下部（最新）を表示する。
        self.assertIn("function selectScrollPlan(changed, wasUnread, hasSaved)", SOURCE)
        self.assertIn("if (wasUnread) return { restore: false, jump: true };", SOURCE)
        self.assertIn("const plan = selectScrollPlan(changed, wasUnread, state.logScroll[session.id] != null);", SOURCE)
        self.assertNotIn("function firstUnreadIndex", SOURCE)
        self.assertNotIn("state.unreadFrom", SOURCE)


class SessionListNoJumpTest(unittest.TestCase):
    def test_selected_unread_keeps_its_position(self):
        # 選択した瞬間に未読→既読へ並び替わらないよう、選択時点の未読位置を保つ。
        self.assertIn("if (changed) state.selectedWasUnread = wasUnread ? session.id : null;", SOURCE)
        self.assertIn("unread: isNew(s) || state.selectedWasUnread === s.id", SOURCE)
        self.assertIn("state.selectedWasUnread = null;", SOURCE)


class MessageCacheTest(unittest.TestCase):
    def test_reopen_renders_cached_messages_first(self):
        self.assertIn("function cacheMessages(cache, sessionId, entry, max)", SOURCE)
        self.assertIn("const cached = cachedMessages(state.msgCache, session.id);", SOURCE)
        self.assertIn("if (cached) renderMessages(cached.messages || []);", SOURCE)
        self.assertIn("state.msgCache = cacheMessages(state.msgCache, sid, {", SOURCE)
        self.assertIn("MESSAGE_CACHE_MAX_MSGS", SOURCE)


class RelativeTimeRefreshTest(unittest.TestCase):
    def test_relative_times_refresh_without_full_render(self):
        self.assertIn('when.className = "reltime";', SOURCE)
        self.assertIn("when.dataset.at = String(session.updated || 0);", SOURCE)
        self.assertIn("function refreshRelativeTimes(root)", SOURCE)
        self.assertIn("if (!document.hidden) refreshRelativeTimes();", SOURCE)
        self.assertIn("if (!document.hidden && !state.poll) loadSessions(true);", SOURCE)


class FastFirstPaintTest(unittest.TestCase):
    def test_first_load_renders_tail_before_full_history(self):
        # 初めて開くセッションは、全履歴より先に最新100件を出して待ち時間を減らす。
        self.assertIn('"&limit=100&tail=1" + wakeParam', SOURCE)
        # 停止中の pod を読むだけでは起こさない（起動は「起動して読み込む」で wake=1）。
        self.assertIn('const wakeParam = (opts && opts.wake) ? "&wake=1" : "";', SOURCE)
        self.assertIn("loadMessages({fast: !cached && !state.restoreScrollFor, loading: true})", SOURCE)
        self.assertIn("loadSeq", SOURCE)
        self.assertIn("seq !== state.loadSeq", SOURCE)
        # 古い応答は捨てる（切替後に前のセッションを描かない）。
        self.assertIn("seq !== state.loadSeq || !state.current || state.current.id !== sid", SOURCE)


if __name__ == "__main__":
    unittest.main()
