// baton の UI（index_html() の本体）を jsdom で起動し、擬似 API につないで
// 主スレッド処理（JS と DOM の組み立て）の所要を測る。レイアウト・描画は
// 含まれない（jsdom には無い）ので、絶対値ではなく処理間の比率と修正前後の
// 比較に使う。製品の挙動には関わらない開発用の道具。
//
// 使い方（リポジトリの外に作業場所を用意する。jsdom はテストに不要なので
// リポジトリには入れない）:
//   mkdir -p /tmp/opencode/ui-bench && cd /tmp/opencode/ui-bench
//   npm init -y && npm install jsdom
//   cd <リポジトリ> && python3 - <<'EOF'
//   import importlib.machinery, importlib.util, sys
//   loader = importlib.machinery.SourceFileLoader("baton", "baton")
//   spec = importlib.util.spec_from_loader("baton", loader)
//   m = importlib.util.module_from_spec(spec); sys.modules["baton"] = m
//   loader.exec_module(m)
//   open("/tmp/opencode/ui-bench/index.html", "w", encoding="utf-8").write(m.index_html())
//   EOF
//   NODE_PATH=/tmp/opencode/ui-bench/node_modules \
//     BATON_HTML=/tmp/opencode/ui-bench/index.html node scripts/ui-bench/bench.js 600
//   （引数は擬似会話の件数。修正前後を比べるときは両方の版で index.html を
//   書き出して BATON_HTML を切り替える）
//
// 読み方の注意:
// - 擬似会話の本文は毎チック変える（変えないと署名が一致して再描画されず、
//   何も測れない）。
// - jsdom では DOM を変更した直後の document.querySelector が文書の要素数に
//   比例して遅い（1.7万要素で約7ms/回）。updateHeader が遅く見えるのはこれで、
//   実ブラウザでは起きない。
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const TOTAL = Number(process.argv[2] || 600);
const html = fs.readFileSync(process.env.BATON_HTML || path.join(__dirname, "index.html"), "utf8");

// ---- 擬似会話 -------------------------------------------------------------
function codeBlock(i) {
  const lines = [];
  for (let k = 0; k < 14; k++) {
    lines.push(`function step${k}(value${k}) {`, `  // ${i}-${k} 番目の処理。値を正規化して返す。`,
      `  const next = (value${k} || 0) + ${k};`, `  return next > 10 ? next - 10 : next;`, `}`);
  }
  return "```js\n" + lines.join("\n") + "\n```\n";
}
function assistantText(i) {
  const out = [];
  out.push(`## 結論 ${i}\n`, "確認しました。詳細は以下のとおりです。\n");
  for (let k = 0; k < 3; k++) {
    out.push(`- 項目 ${k} は **正常** です。` + "`.config/opencode/AGENTS.md` を参照しました。" + "説明を少し長めに書いて、実測の会話に近づけます。".repeat(3) + "\n");
  }
  out.push("", "| 項目 | 値 | 備考 |", "| --- | --- | --- |", "| a | 1 | なし |", "| b | 2 | あり |", "| c | 3 | 要確認 |", "");
  out.push(codeBlock(i));
  out.push("次のステップとして [README](https://example.com/readme) を確認します。\n");
  return out.join("\n");
}
function userText(i) {
  return "進めて " + i + "。" + "前提を確認して、テストを通してから報告して。".repeat(2);
}
const messages = [];
for (let i = 0; i < TOTAL; i++) {
  const user = i % 2 === 0;
  messages.push({ role: user ? "user" : "assistant", id: "msg_" + i, index: i,
    text: user ? userText(i) : assistantText(i), time: 1766600000000 + i * 1000 });
}
const avgKB = (JSON.stringify(messages).length / messages.length / 1024).toFixed(1);

// ---- 擬似 API -------------------------------------------------------------
const fetchLog = [];
const unknown = new Map();
function conversation(limit) { return messages.slice(Math.max(0, messages.length - limit)); }
let bump = 0;
function sessionsPayload() {
  const list = [];
  for (let i = 0; i < 50; i++) {
    list.push({ id: i === 0 ? "ses_1" : "ses_" + i, title: "セッション " + i, directory: "/home/kigawa/dev/kigawa-net/baton",
      projectID: "p1", archived: false, active: i === 0, updated: 1766600000000 + i * 1000 + (i === 3 ? bump : 0), viewed: 1766600000000 + i,
      backend: "main", time: { created: 1766600000000 + i * 1000, updated: 1766600000000 + i * 1000 } });
  }
  return list;
}
let running = true;
let t0 = performance.now();
async function fakeFetch(input, options) {
  const url = new URL(typeof input === "string" ? input : input.url, "http://localhost:8788");
  const p = url.pathname;
  const method = (options && options.method) || "GET";
  let body = {};
  if (p === "/messages") {
    const limit = Number(url.searchParams.get("limit") || 20);
    body = { sessionID: "ses_1", messages: conversation(limit), running, run: running ? { tool: "bash", name: "テスト実行" } : null,
      steps: running ? [{ tool: "bash", name: "npm test", status: "running" }] : [], inbox: 0 };
  } else if (p === "/sessions") {
    body = { sessions: sessionsPayload() };
  } else if (p === "/shortcuts") {
    body = { shortcuts: {} };
  } else if (p === "/projects") {
    body = { projects: [{ id: "p1", name: "baton", directory: "/home/kigawa/dev/kigawa-net/baton" }] };
  } else if (p === "/ui-state") {
    body = method === "GET" ? { state: {} } : { ok: true };
  } else if (p === "/health") {
    body = { ok: true, version: "0.10.564" };
  } else {
    unknown.set(method + " " + p, (unknown.get(method + " " + p) || 0) + 1);
    body = {};
  }
  const text = JSON.stringify(body);
  fetchLog.push({ t: performance.now() - t0, p, q: url.search, bytes: text.length, method });
  return new Response(text, { status: 200, headers: { "Content-Type": "application/json" } });
}

// ---- 起動 -----------------------------------------------------------------
const virtualConsole = new VirtualConsole();
const errors = [];
virtualConsole.on("jsdomError", (e) => { errors.push("jsdomError: " + (e && e.message || e)); });
virtualConsole.on("error", (...a) => { errors.push("console.error: " + a.map(String).join(" ").slice(0, 300)); });
const dom = new JSDOM(html, {
  runScripts: "dangerously",
  url: "http://localhost:8788/",
  pretendToBeVisual: true,
  virtualConsole,
  beforeParse(window) {
    window.fetch = fakeFetch;
    window.matchMedia = (q) => ({ matches: false, media: q, onchange: null, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent() { return false; } });
    window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    window.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} takeRecords() { return []; } };
    window.requestIdleCallback = (fn) => setTimeout(() => fn({ timeRemaining: () => 50 }), 1);
    window.cancelIdleCallback = (id) => clearTimeout(id);
    window.scrollTo = () => {};
    window.HTMLElement.prototype.scrollTo = () => {};
    window.HTMLElement.prototype.scrollIntoView = () => {};
    window.Notification = { permission: "default", requestPermission: async () => "default" };
    if (!window.CSS) window.CSS = { escape: (s) => String(s).replace(/[^a-zA-Z0-9_-]/g, (c) => "\\" + c) };
    if (!window.navigator.clipboard) window.navigator.clipboard = { writeText: async () => {}, readText: async () => "" };
    if (!window.navigator.sendBeacon) window.navigator.sendBeacon = () => true;
    if (window.HTMLDialogElement && !window.HTMLDialogElement.prototype.showModal) {
      window.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
      window.HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
    }
  },
});
const bootMs = performance.now() - t0;
const window = dom.window;
const document = window.document;

// ---- 計測用のラップ -------------------------------------------------------
const marks = {};
function wrap(name) {
  const fn = window[name];
  if (typeof fn !== "function") return;
  window[name] = function () {
    const t = performance.now();
    try { return fn.apply(this, arguments); } finally {
      const m = marks[name] || (marks[name] = { n: 0, ms: 0 });
      m.n++; m.ms += performance.now() - t;
    }
  };
}
["renderMessages", "renderMarkdown", "renderSessions", "paintRunningDetail", "updateHeader", "messagesSig", "messagesContentSig",
  "decorateCodeBlocks", "refreshPendingQ", "detectFinished", "markSessionRead", "rememberSnippet",
  "msgDivSig", "placeLogItem", "logAnchor", "applyLogAnchor", "updateLogBottomBtn", "syncMenuBadge"].forEach(wrap);
function resetMarks() { for (const k of Object.keys(marks)) { marks[k].n = 0; marks[k].ms = 0; } }
function marksLine() {
  return Object.keys(marks).filter((k) => marks[k].n).map((k) => `${k} ${marks[k].n}回/${marks[k].ms.toFixed(1)}ms`).join(", ");
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, ms) {
  const end = performance.now() + ms;
  while (performance.now() < end) { if (fn()) return true; await sleep(10); }
  return false;
}
const out = (s) => process.stdout.write(s + "\n");
const median = (a) => { const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
const state = () => window.eval("state");
const logNodes = () => document.getElementById("log").getElementsByTagName("*").length;

// #log 直下の追加・削除（発言の要素が動かされた回数）を数える。
const logMut = { added: 0, removed: 0 };
const mo = new window.MutationObserver((recs) => {
  for (const m of recs) { logMut.added += m.addedNodes.length; logMut.removed += m.removedNodes.length; }
});
mo.observe(document.getElementById("log"), { childList: true });
function logMutDelta() {
  const d = { added: logMut.added, removed: logMut.removed };
  logMut.added = 0; logMut.removed = 0;
  return d;
}

(async () => {
  out(`会話: ${messages.length} 件・1発言平均 ${avgKB} KB・全体 ${(JSON.stringify(messages).length / 1048576).toFixed(2)} MB`);
  out(`起動(HTML解釈+スクリプト実行): ${bootMs.toFixed(0)} ms`);
  const tInit = performance.now();
  const ready = await waitFor(() => window.eval("typeof state !== 'undefined' && !!state.sessionHistoryReady"), 20000);
  out(`初期化完了(init): ${(performance.now() - tInit).toFixed(0)} ms (${ready ? "完了" : "未完了"})`);
  const boot = fetchLog.filter((f) => f.t < tInit + (performance.now() - tInit));
  out("  init 中の取得(時刻ms ルート サイズKB): " + boot.map((f) => `${f.t.toFixed(0)} ${f.method} ${f.p} ${(f.bytes / 1024).toFixed(0)}`).join(" | "));

  // ---- B. セッションを開く（初回描画） -----------------------------------
  const tOpen = performance.now();
  fetchLog.length = 0; resetMarks(); logMutDelta();
  await window.selectSession("ses_1");
  await sleep(300);
  const openMs = performance.now() - tOpen;
  const openBytes = fetchLog.filter((f) => f.p === "/messages").reduce((n, f) => n + f.bytes, 0);
  const om = logMutDelta();
  out(`\n[セッションを開く] ${openMs.toFixed(0)} ms・/messages 取得 ${(openBytes / 1048576).toFixed(2)} MB・log の要素数 ${logNodes()}・log 直下の追加 ${om.added}/削除 ${om.removed}`);
  out("  内訳: " + marksLine());

  // ---- C. 実行中のポーリング（末尾が伸びる） ------------------------------
  async function streamTicks(label, ticks) {
    const last = messages[messages.length - 1];
    const base = last.text;
    const totals = [], fetched = [];
    const acc = {};
    let added = 0, removed = 0;
    const sum = (k) => acc[k] || (acc[k] = { n: 0, ms: 0 });
    for (let k = 0; k < ticks; k++) {
      last.text = base + "\n\n" + "追記の段落です。".repeat(12) + "（" + k + "）" + (k % 4 === 3 ? "\n\n" + codeBlock(k) : "");
      last.time += 1500;
      fetchLog.length = 0; resetMarks(); logMutDelta();
      const t = performance.now();
      await window.loadMessages({ poll: true });
      totals.push(performance.now() - t);
      await sleep(0);
      const d = logMutDelta(); added += d.added; removed += d.removed;
      for (const k of Object.keys(marks)) { sum(k).n += marks[k].n; sum(k).ms += marks[k].ms; }
      fetched.push(fetchLog.filter((f) => f.p === "/messages").reduce((n, f) => n + f.bytes, 0));
    }
    last.text = base;
    const one = (k) => acc[k] ? `${k} ${acc[k].n}回/${acc[k].ms.toFixed(0)}ms` : "";
    out(`\n[${label}] 1回のポーリング（中央値）: ${median(totals).toFixed(1)} ms・最大 ${Math.max(...totals).toFixed(1)} ms・log の要素数 ${logNodes()}`);
    out(`  /messages 取得/回（中央値）: ${(median(fetched) / 1024).toFixed(0)} KB・log 直下の 追加/削除（${ticks}回の合計）: ${added}/${removed}`);
    out(`  内訳（${ticks}回の合計）: ` + ["renderMessages", "messagesSig", "messagesContentSig", "msgDivSig", "placeLogItem", "renderMarkdown", "renderSessions", "updateHeader", "markSessionRead"].map(one).filter(Boolean).join(", "));
  }
  await streamTicks("実行中ポーリング・表示200件", 30);

  // ---- D. 「以前の発言を表示」で全件を並べた状態 --------------------------
  window.eval("showOlderMessages()");
  await sleep(600);
  if (state().messageLimit < messages.length) { window.eval("showOlderMessages()"); await sleep(600); }
  out(`\n「以前を表示」後: messageLimit=${state().messageLimit}・log の要素数 ${logNodes()}`);
  await streamTicks("実行中ポーリング・全件表示", 30);

  // ---- E. 待機中の一覧更新（5秒ごと） -------------------------------------
  async function idleSessions(label, mutate) {
    const times = [];
    let renders = 0;
    for (let k = 0; k < 15; k++) {
      if (mutate) bump += 1000;
      resetMarks();
      const t = performance.now();
      await window.loadSessions(true);
      times.push(performance.now() - t);
      renders += marks.renderSessions.n ? 1 : 0;
    }
    out(`${label}: 中央値 ${median(times).toFixed(1)} ms（最終回の内訳: ${marksLine()}）`);
  }
  out("");
  await idleSessions("待機中の loadSessions・変わらず", false);
  await idleSessions("待機中の loadSessions・他セッションが更新", true);

  // ---- F. 実行終了 --------------------------------------------------------
  running = false;
  fetchLog.length = 0; resetMarks();
  const t = performance.now();
  await window.loadMessages({ poll: true });
  await sleep(50);
  out(`\n[実行終了を反映] ${(performance.now() - t).toFixed(1)} ms: ${marksLine()}`);

  if (unknown.size) out("\n未定義のルート（空応答）: " + [...unknown.entries()].map(([k, v]) => `${k}×${v}`).join(", "));
  if (errors.length) out("\nエラー（先頭5件）:\n  " + errors.slice(0, 5).join("\n  "));
  window.close();
})().catch((e) => { out("HARNESS ERROR: " + (e && e.stack || e)); try { window.close(); } catch (_) {} process.exit(1); });
