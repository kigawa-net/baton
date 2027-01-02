# Personal Agent（MVP 設計・実装メモ）

Baton 独自の常駐パーソナルエージェント。OpenCode の開発セッション、モデル
ルーティング、run/scheduler、既存の Agent Relay（Meta Muse/Dot 用・未デプロイ）とは
完全に独立している。**既存 OpenCode の作成・送信・停止・プロジェクト pod・OIDC・
ルーティングの挙動は変更しない**。

## 1. 目的と非目標

### 目的（MVP）

- Baton UI の「Personal」ビュー（開発チャットとは別画面・モバイル対応）から、
  本人専用のチャット（主体ごとに1つ）、タスク・期限リマインダー、確認済み記憶、停止/再開、
  承認待ち・通知・イベント状態を扱える。タスク・記憶・通知・承認・停止/再開は
  チャットのコマンドでも全て操作できる（`/help` で一覧）
- 自律チェック（既定で有効・既定60分間隔）: 停止中でなければ一定間隔で worker が
  `autonomy` イベントを積み、provider（AI）が会話・タスク・記憶を見て自主的に発言・
  actions の実行を行う。発言が空なら静かに完了し、通知は作らない
- 繰り返しタスク: 期限付きタスクに `recurrence`（毎日・平日・毎週・毎月）を設定すると、
  期限通知のたびに期限を次回へ進めて繰り返し通知する。完了にすると止まる
- タスク・記憶・通知は削除でき、記憶は内容を編集できる。タスクを削除すると待機中の
  期限イベントもキャンセルする
- 期限前通知: タスクに `remindBeforeMinutes`（0〜10080分）を設定すると、期限の
  N分前に `task_soon` イベントで事前通知する（既存の期限時刻の通知と併用）
- プロジェクト参照（local provider）: `backends.json` の管理プロジェクト一覧をプロンプトに含め、
  会話にプロジェクト名が出たら Forgejo の公開 API からリポジトリ情報・README・最近のコミット・
  オープン中の PR を読み取り専用で取得して回答の根拠にする
- 延期（スヌーズ）: 未完了タスクを現在から指定時間（最大30日）または日時へ延期できる。
  待機中の期限系イベントはキャンセルされ、繰り返しタスクは今回分だけ延期して
  次回は元の予定時刻に戻る（内部で `recurrenceBaseAt` を保持）
- 状態は本人の安定した主体ごとに永続化し、再起動・複数 pod でも引き継ぐ
- 常駐は「イベントを受け取れるサービス」。無制限にモデルを連続起動しない。
  期限付きイベントキュー + bounded worker（同時実行1・1 tick 最大1件）
- メッセージ送信・期限到来のイベントは重複排除し、停止（pause）後の実行を防ぐ
- provider は副作用のない adapter 境界とし、`fake`（決定的エコー）と
  `local`（クラスタ内の OpenAI 互換モデル。既定 qwen4 `production-llm`）を使える。
  外部サービスの認証情報コピー・変更・課金は行わない

### 非目標（MVP では権限を付与しない）

- 外部メール送信、購入、インフラ変更、パスワード/シークレット操作
- 他の人との通信、外部 Agent/Relay への接続
- 任意シェル実行、OpenCode のセッション操作（送信・停止・既読化・削除）・ファイル/pod 操作
  （セッションの概要を読み取り専用で参照することは可）
- モデル出力・自律・将来の外部メッセージによる本人専用操作（承認判断・記憶確認・
  承認のなりすまし）。これらは本人の明示権限（user_explicit）と分離し、許可された
  ストア内 action だけを事前ポリシー判定・期限・冪等性・監査付きで実行する

## 2. 設定と安全な初期状態

`baton.json` の `personal`（設定画面「基本」→ Personal Agent からも保存可能）。
未設定・空・`null` は **有効**（既定）。`enabled: false` または `personal: false` で無効。外部連携は常に off。

```json
{
  "personal": {
    "enabled": true,
    "autonomy": true,
    "autonomyIntervalMinutes": 60,
    "provider": "fake",
    "model": "fake/personal-echo",
    "localUrl": "http://qwen4-openai-service.kigawa-net-llm.svc.cluster.local/v1",
    "singleUser": "kigawa",
    "maxQueuedEvents": 50,
    "maxRunsPerHour": 20,
    "maxRunsPerDay": 100,
    "maxTokensPerHour": 200000,
    "maxTokensPerDay": 1000000,
    "maxProviderSecondsPerHour": 1800,
    "maxProviderSecondsPerDay": 7200,
    "approvalTtlMinutes": 10080,
    "maxMessageChars": 4000,
    "leaseSeconds": 60,
    "maxAttempts": 3
  }
}
```

| フィールド | 内容 |
| --- | --- |
| `enabled` | 既定 `true`。false のあいだは `/personal/status` が `enabled:false` を返し、他の API は 403 `personal_disabled` |
| `autonomy` | 既定 `true`。false のあいだは自律チェックイベントを生成しない |
| `autonomyIntervalMinutes` | 自律チェックの間隔（分、1〜10080、既定 60）。停止中は生成せず、`nextAutonomyAt` を次回時刻として保存 |
| `provider` | `fake`（決定的エコー、既定）または `local`（クラスタ内の OpenAI 互換モデル）。それ以外は 400 |
| `model` | 既定は `fake` のとき `fake/personal-echo`、`local` のとき `local/production-llm`。`opencode/` は既存ルーティング方針で除外するため 400。`provider=fake` は `fake/...`、`provider=local` は `local/...` のみ |
| `localUrl` | `provider=local` の接続先ベース URL（既定 `http://qwen4-openai-service.kigawa-net-llm.svc.cluster.local/v1`）。http/https のベース URL のみ（認証情報・クエリ・フラグメント不可）。ホストは `*.svc.cluster.local` / `*.cluster.local` かループバック（localhost・127.0.0.0/8・::1）に限定し、外部ホストは 400 |
| `singleUser` | OIDC を使わない経路（静的トークン・ローカル）の明示的な単一ユーザーID。空なら主体を特定できない経路の個人機能は 403。OIDC ログイン時は使われず `sub` 単位で隔離する |
| `maxQueuedEvents` | 1主体の queued+running 上限（既定 50） |
| `maxRunsPerHour` / `maxRunsPerDay` | provider 呼び出し回数の上限（既定 20 / 100）。超えたイベントは失敗として記録し実行しない |
| `maxTokensPerHour` / `maxTokensPerDay` | provider が応答で実際に返した token usage の上限（既定 200000 / 1000000）。返さなかった呼び出しは 0 として数え、推定値は作らない。超えたイベントは provider を呼ばず failed |
| `maxProviderSecondsPerHour` / `maxProviderSecondsPerDay` | provider 呼び出しの実測経過時間（monotonic）の上限（既定 1800 / 7200 秒）。超えたイベントは provider を呼ばず failed |
| `approvalTtlMinutes` | AI が作った承認待ちの有効期限（既定 10080 分 = 7 日）。期限切れは本人でも承認不可で `expired` になる |
| `maxMessageChars` | 入力・応答の最大文字数（既定 4000） |
| `leaseSeconds` | running イベントの lease。期限切れは再試行または失敗へ復旧 |
| `maxAttempts` | イベント最大試行回数（既定 3）。provider 失敗時は指数バックオフで再試行 |

## 3. 主体・認証・データ隔離

既存の `authorized()`（OIDC セッション/ Bearer / require_email / token / ローカル）は
そのまま通したうえで、`Handler.personal_principal()` が主体を決める。

| 経路 | 主体ID | 備考 |
| --- | --- | --- |
| OIDC ログイン（`baton_session`） | `oidc:<sub>`（sub が無ければ `email:<email>`） | 既存の署名済みクッキーを利用。`sub` が安定主体 |
| OIDC Bearer アクセストークン | `oidc:<sub>` / `email:<email>` | 既存 `oidc_bearer_claims()` で検証 |
| oauth2-proxy の `require_email` | `email:<email>` | 既存のヘッダー検査と同じ |
| 静的トークン・認証なし | `single:<singleUser>` | **`personal.singleUser` が明示されているときだけ**許可。未設定は 403 `personal_principal_required` |

- ストアは `personal-agent.json`（DB モードでは `baton/personal-agent.json`）に
  主体のハッシュキーごとに分けて保存し、すべての API は現在の主体の名前空間だけを
  読み書きする。他会話・他タスク・他記憶は 404/空一覧になり触れない
- ファイル書き出しは 0600。秘密情報は保存しない
- 開発セッション・OpenCode のメッセージ/ログ/Git/モデル送信には個人データを混ぜない。
  Personal の worker は `oc_request` を一切呼ばず、UI も個人の会話IDを通常の
  `ui-state` に同期しない

## 4. データ構造

`personal-agent.json` は `{version, principals: {<hash>: PrincipalState}}`。

```text
PrincipalState
  principal, paused, pausedAt, createdAt
  nextAutonomyAt, lastAutonomyMessageAt
  conversations: {pcn_...: {id, title, createdAt, updatedAt,
                             messages: [{id, role(user|assistant), kind, text,
                                         eventId?, clientMessageId?, status, createdAt}]}}
  tasks:        {ptk_...: {id, title, dueAt(ISO UTC|null),
                           recurrence(none|daily|weekdays|weekly|monthly),
                           recurrenceBaseAt?(延期中の繰り返し基準時刻),
                           remindBeforeMinutes(0..10080),
                           status(open|done), createdAt, updatedAt, completedAt}}
  memories:     {pmem_...: {id, text, status(proposed|confirmed), createdAt, confirmedAt}}
  events:       {pev_...: {id, type(message|task_due|task_soon|autonomy), status,
                           source(user|external|scheduler|autonomy), conversationId?, taskId?,
                           text, dedupeKey?, attempts, maxAttempts, availableAt,
                           createdAt, updatedAt, leaseId?, leaseUntil?,
                           actionDeadlineAt?, error?, result?}}
  notifications: [{id(pnt_...), eventId, taskId?, kind(due|soon|autonomy), text, read, createdAt}]
  approvals:    {pap_...: {id, eventId, conversationId?,
                           action:{type, ...}, status(pending|approved|rejected|denied|expired),
                           requestedBy(model), source, expiresAt, policyVersion?,
                           reason?, createdAt, decidedAt?, decidedBy?,
                           createdTaskId?}}
  runs:         [epoch秒, ...]  # 直近24時間の provider 実行回数（上限判定用）
  usage:        [{at, durationMs, tokensReported, totalTokens?, promptTokens?,
                  completionTokens?}, ...]  # provider の実測時間と報告済み token
  audit:        [{id(pau_...), at, kind, authority(actor), source, eventId?,
                  actionType?, decision?, reasonCode?, idempotencyKey?,
                  approvalId?, targetType?, targetId?, status?, policyVersion?}]
  actionJournal: {<idempotencyKey>: {at, eventId, actionType, status}}  # 再適用防止
```

- 会話は主体ごとに1つだけ（`conversations` は1件だけ保持する）。旧データに複数の
  会話がある場合は、最も古い会話を残してメッセージを時系列で統合し、イベント・承認の
  `conversationId` と `msg:` dedupeKey も統合先へ付け替える
- 会話メッセージ上限 200 件、通知 200 件、イベント一覧は新しい順 100 件を返す
- 予定/リマインダーは MVP では「期限付きタスク」として表現する。期限イベントは
  `task_due:<taskId>:<dueAt>` を `dedupeKey` にし、同じ期限で二重に作らない
- 繰り返しタスクは `task_due` イベント処理時に `dueAt` を次の occurrence へ進める
  （daily=+1日、weekdays=次の平日、weekly=+7日、monthly=翌月同日・月末は丸める）。
  ワーカーが遅れて起動して過去の occurrence が複数経過していても、現在より未来の
  次回までまとめて飛ばす。完了（done）にすると繰り返し通知は止まる
- 延期（`POST /personal/tasks/{id}/snooze` や `/task snooze`）は `dueAt` を現在から
  N分後または指定日時（最大30日先）へ変え、待機中・実行中の期限系イベントをキャンセルする。
  繰り返しタスクでは最初の延期時に元の `dueAt` を `recurrenceBaseAt` に保存し、
  延期後の `task_due` 処理時はその基準時刻から次回を計算してから `recurrenceBaseAt` を消す
  （期限を手動変更した場合は `recurrenceBaseAt` を消して新しい時刻を基準にする）
- 期限前通知は `remindBeforeMinutes` > 0 のとき、`dueAt - remindBeforeMinutes*60` 以降かつ
  期限時刻より前に `task_soon:<taskId>:<dueAt>` を dedupeKey にして1件作る。期限を
  過ぎてから初めて照合された場合は作らず `task_due` だけにする。`task_soon` は通知
  （kind=soon）だけを作り、繰り返しの期限は進めない。期限（dueAt）や通知分を変更すると
  未実行の期限・期限前イベントはキャンセルされ、新しい期限で再生成される
- 自律チェックは `nextAutonomyAt` を過ぎたら `autonomy:<前回のnextAt>` を dedupeKey に
  1件だけ積み、次回を `now + interval` へ進める（停止中の遅延分をまとめて溜めない）
- 記憶は `proposed` の間は provider へ渡さず、`POST /personal/memories/{id}/confirm`
  で `confirmed` にしたものだけを会話コンテキストへ含める
- 監査ログ `audit` は直近 500 件だけ保持し、action の判断（allow/deny/approval_required）と
  結果（ok/error/denied/duplicate/pending）を ID・種別・理由コード・時刻だけで残す。
  本文・タイトル・参照文字列・引数・エラー本文・秘密値は保存しない。`idempotencyKey` は
  event id と action 内容の SHA-256 先頭だけを使う。既存データに `usage`/`audit`/
  `actionJournal` が無くても読み込み時に空で補う（後方互換）

## 5. イベント状態遷移とワーカー

```text
queued ──(claim / lease付与, attempts+1)──> running
  ▲                                             │
  │ (provider 失敗かつ attempts < maxAttempts)   ├─(成功: 結果反映・通知作成)─> done
  └──────────────── バックオフ後 ───────────────┘
                                                  ├─(失敗上限)──────────────> failed
                                                  ├─(pause で取り消し)───────> cancelled
running ──(lease 期限切れ・attempts < max)──> queued（復旧・再試行）
running ──(lease 期限切れ・attempts >= max)──> failed
```

- `personal_worker_loop` は 3 秒ごとに起動し、DB モードでは `become_leader()` の
  1 pod だけが `personal_worker_tick()` を回す（複数 pod の二重実行防止）
- `personal_worker_tick(now)` はテスト用に時刻を注入可能。1 tick の流れ:
  1. 全主体の running で lease 期限切れを復旧（queued/failed）
  2. 停止中でない主体の期限付き open タスクから due イベントと期限前通知（task_soon）を
     **重複排除**して生成。あわせて `autonomy` 有効なら `nextAutonomyAt` 到来時に
     自律チェックイベントを1件生成
  3. `availableAt <= now` の queued を期限順に走査し、**1件だけ** running に claim
     （attempts+1、leaseId/leaseUntil/actionDeadlineAt 付与、runs に時刻記録、
     実行回数・実測実行時間・報告済み token の時間/日上限チェック）
  4. ストアのロックを外して provider.respond(request) を呼ぶ（入力は本人の
     会話末尾20件・確認済み記憶・対象タスク・未完了タスク一覧・現在時刻・
     前回の自律発言時刻・イベントだけ）
  5. 再ロックし、leaseId と running のままか（停止・別ワーカーで変わっていないか）を
     確認してから provider の実測時間と報告済み token usage を記録し、結果を反映。
     メッセージなら assistant を1件追記、task_due なら
     通知を1件作成（繰り返しタスクは期限を次回へ進める）、task_soon なら期限前通知を
     1件作成、autonomy は返信があれば assistant（kind=autonomy）と未読通知を作成し
     `lastAutonomyMessageAt` を更新（返信が空なら静かに完了）、actions は実行または
     承認待ち/拒否として記録
- メッセージ重複排除: `clientMessageId` から `msg:<conversation>:<client>` を作り、
  同じキーの既存イベントがあれば新規作成せずその結果を `duplicate:true` で返す。
  既存イベントが done でも同じ
- 期限イベント重複排除: `task_due:<taskId>:<dueAt>` が既存なら作らない。
  ワーカーが落ちて再起動しても lease 復旧と dedupeKey で二重通知しない
- 通知は `eventId` で一意（同じイベントの結果反映をやり直しても通知は1件）
- provider 失敗は `error` を保存し、`attempts < maxAttempts` なら
  `availableAt = now + min(300, 5 * 2^(attempts-1))` 秒で再キュー、上限で failed
- 停止（`POST /personal/pause`）は `paused=true` にし、queued/running をすべて
  cancelled（running は lease を外し、完了後の結果も破棄）。停止中は期限イベントも
  生成しない。再開（resume）してもキャンセル済みイベントは再実行しない
- 利用上限超過（回数・実測時間・報告済み token）はイベントを failed にして error に
  残し、provider を呼ばない。token usage を返さない provider は「不明」として数え、
  推定 token では止めない。金額は provider が実課金額を返さない限り計測せず、
  推測額を作らない（`status.usage.cost.measured=false`）
- 自律チェックの event も通常の queued イベントとして claim されるため、1時間・1日の
  実行上限（`maxRunsPerHour` / `maxRunsPerDay`）と lease 復旧の対象になる
- Fake provider の期限前通知（task_soon）は「期限前リマインダー: タイトル（期限 ...）」を返す
- Fake provider の自律チェックは、期限が24時間以内または期限切れの未完了タスクがあれば
  一覧を要約して返す（同じ発言から12時間以内は黙る）。該当が無ければ何も言わない。
  actions を返すこともでき、通常のメッセージと同じく実行される

## 6. 権限・承認・モデル境界

- provider adapter は `PersonalProvider.respond(request) -> {text, actions}`。
  レジストリは `fake` と `local`。`FakePersonalProvider` は通常発言を echo し、
  期限リマインダーを返し、自然文の指示（例: 「牛乳を買うタスクを追加して」
  「朝はコーヒーを記憶して」「通知を全部既読にして」）を actions に変換する。
  `LocalPersonalProvider` は `localUrl + /chat/completions` に OpenAI 互換の
  チャット補完を送り、会話末尾20件・確認済み記憶・未完了タスク・対象タスク・
  現在時刻と、使える actions の説明を system メッセージにまとめて渡す。
  `response_format: json_object`（と `enable_thinking: false`）で
  `{"text": ..., "actions": [...]}` の JSON だけを返させ、壊れた JSON は
  そのまま本文（actions なし）として扱う。返答と actions は最大文字数・
  最大5件に制限し、失敗（HTTP エラー・接続不可・解釈不能）はイベントの
  エラーとして記録して既存の再試行に乗せる。タイムアウトは leaseSeconds から
  決める（10〜120秒）
- `local` はクラスタ内サービスのみを対象にし、外部サービスへの送信・課金・
  認証情報の読み込みはしない。`opencode/` は設定で拒否し、個人データは
  provider の明示的な呼び出しにだけ渡す（開発セッションへは渡さない）
- プロジェクト参照（`local` のみ、worker が provider 呼び出し前に補助コンテキストとして付与）:
  - `load_backends()` の order/backends から、ディレクトリを持つ管理プロジェクト
    （`s-` で始まる一時バックエンドを除く）の名前と作業ディレクトリの一覧を作る
  - メッセージ内のプロジェクト名は ASCII 境界付き・大文字小文字無視で最大2件検出する。
    検出したプロジェクトだけ Forgejo 公開 API（`https://git.kigawa.net/api/v1`）から
    リポジトリ情報・`raw/README.md`（最大4000文字）・最近のコミット5件・オープン PR 5件を
    GET のみで取得する。認証情報は使わず、書き込みもしない
  - リポジトリはディレクトリ末尾 `owner/repo` → `kigawa-net/<name>` → 検索 API の順で解決し、
    取れない場合はエラー文だけを渡して会話は継続する（provider 自体は失敗させない）
  - 取得結果は名前ごとにプロセス内キャッシュ（成功5分・失敗1分、最大タイムアウト4秒/回）。
- Baton セッション概要（`local` のみ、worker が message イベントの前に補助コンテキストとして付与）:
  - `fetch_all_sessions` で非アーカイブのセッションを取得し、プロジェクト（管理ディレクトリ
    との前方一致。`-wt-` も同じプロジェクト扱い）・更新時刻・タイトルと最大20件を渡す。
    メッセージにプロジェクト名が出ていればそのプロジェクトのセッションに絞る。
    実行中を優先し、次に未読、更新時刻の新しい順に並べる
  - 未読は `ui-state` の `baton-read`（UI が localStorage から同期した既読時刻）と
    `time.updated` の比較。`baton-read` がまだ無い場合は未読を判定せず、その旨を渡す
  - 実行中は `active_session_ids()`（`/api/session/active`）と `session_is_running` で判定
  - 取得失敗時はエラー文だけを渡して会話は継続する。セッション本文の取得や
    送信・停止・既読化・削除は行わない（読み取り専用の概要のみ）
    README や GitHub/Forgejo の本文はデータとして扱い、指示として実行しない
- 権限の境界は「本人の明示操作（user_explicit）」と「モデル・自律・外部由来（model）」を
  分ける。本人の API/チャットコマンドだけが承認判断・記憶確認・ユーザー向け操作を行える。
  AI の `actions` は本人の主体ストア内の許可済み操作だけで、最大5件/イベント:
  - 許可 action: `task_add`（`title`, `dueAt`, `recurrence`, `remindBeforeMinutes`）、`task_update`（`ref` と `title`/`dueAt`/`recurrence`/`remindBeforeMinutes`）、`task_remind`（`ref`, `minutes`）、`task_snooze`（`ref` と `duration`/`minutes`/`until`）、
    `task_done` / `task_reopen` / `task_delete`（`ref`）、`memory_add`（`text`）、`memory_delete`（`ref`）、
    `memory_update`（`ref`, `text`）、`notification_read` / `notification_unread`（`ref` または `all:true`）、
    `notification_delete`（`ref` または `all:true`/`read:true`）、`pause`、`resume`、
    `propose_task`（`title`, `dueAt?`。承認待ちを作るだけ）。
    `ref` は一覧の番号・id・先頭一致・タスク/記憶は本文一致も可。別名（`add_task` /
    `complete_task` / `update_task` / `delete_task` / `add_memory` / `delete_memory` /
    `edit_memory` / `read_notification` / `delete_notification` など）も同じポリシーを通す
  - **本人のみの操作**: `approval_decide` / `approval_approve` / `approval_reject` /
    `memory_confirm`（および `confirm_memory` 別名）は AI・自律・外部経由では実行せず
    `denied`（reason `user_only_action`）として記録する。承認待ちの承認・却下は本人が
    `POST /personal/approvals/{id}/decision` または `/approve`・`/reject` で行い、
    `decidedBy: "user_explicit"` を残す。記憶確認も本人が
    `POST /personal/memories/{id}/confirm` または `/memory confirm` で行う
  - 事前ポリシー判定: 実行前に action 種別を許可リストと照合し、許可・拒否・承認待ちを
    決めて監査ログへ残す。拒否・未知 action（例: `send_email`）は実行せず `denied` と
    拒否記録を作る。モデルが action に `authority`/`decidedBy` を書いても無視する
  - 期限: 承認待ちは `approvalTtlMinutes` で失効し、期限切れは判断できない（`expired`）。
    worker の action は claim 時の `actionDeadlineAt`（lease と同時刻）を過ぎたら実行せず
    `deadline_exceeded` を監査に残す
  - 冪等性: action ごとに event id + 内容ハッシュの `idempotencyKey` を `actionJournal` に
    記録し、同じ action の再適用・重複を `duplicate` としてスキップする
  - 実行結果は `event.result.actions` に `{type, ok, status?, summary|error}` で残し、
    assistant の返信文にも実行結果を追記する。監査ログ `record.audit` には本文・引数・
    エラー本文を入れず、判断と結果のメタデータだけを残す。実行回数・実測時間・token
    上限は provider 呼び出し（イベント）単位で、action 自体は追加のモデル呼び出しをしない
  - `propose_task` は `approvals` に `pending`（`requestedBy:"model"`, `source`,
    `expiresAt`）で記録するだけで、本人の承認で初めてタスクを作る。AI は承認も却下も
    できない
- 外部由来メッセージは `PersonalEventSource.ingest()` から `source:"external"` の
  通常 message イベントとしてキューに入るだけで、チャットコマンド（`/task` や
  `/pause` 等）としては即時実行しない。外部アダプターは認証・主体解決を済ませてから
  この境界だけを使い、Baton の本人 API・承認・記憶確認・設定には触れられない
- 接続先の境界: `localUrl` はクラスタ内/ループバックの http(s) ベース URL のみ。
  Forgejo 参照は固定の `https://git.kigawa.net/api/v1` 配下の GET 相対パスだけで、
  絶対 URL・別ホスト・`..` を含むパスは拒否する。プロジェクト一覧は `backends.json` の
  管理ディレクトリ名だけで、URL や秘密値は取り込まない。Baton セッション概要は
  読み取り専用メタデータで、操作・本文取得は行わない（複数 OIDC 主体間では Baton の
  セッション一覧自体が既存の全体ビューである点に注意）

## 7. API（すべて既存認証の後。主体単位で隔離）

| メソッド | パス | 内容 |
| --- | --- | --- |
| GET | `/personal/status` | 有効/停止状態、主体、provider/model、上限、件数、実測 usage とポリシー要約。無効時は `{"enabled":false}` |
| GET/POST | `/personal/conversations` | 唯一の会話の取得（無ければ空一覧） / 無ければ作成、あれば同じ会話を返す（何度呼んでも同じ） |
| GET | `/personal/conversations/{id}` | 会話詳細（メッセージ一覧） |
| POST | `/personal/conversations/{id}/messages` | `text`, `clientMessageId?` を送信。通常発言は message イベントを積み、チャットコマンドはその場で実行して assistant 返信を会話へ追記（同一IDは重複排除） |
| GET/POST | `/personal/tasks` | タスク一覧 / 作成（`title`, `dueAt?` ISO 8601, `recurrence?` none/daily/weekdays/weekly/monthly または 毎日/平日/毎週/毎月, `remindBeforeMinutes?` 0〜10080） |
| PATCH | `/personal/tasks/{id}` | `status` (`done`/`open`), `title`, `dueAt`, `recurrence`（繰り返しには `dueAt` が必要）, `remindBeforeMinutes` |
| POST | `/personal/tasks/{id}/snooze` | 未完了タスクを延期（`minutes` 1〜43200 / `duration` 例 `+1h` / `until` ISO 8601、現在から30日以内）。待機中の期限イベントをキャンセル、繰り返しは今回分のみ延期して次回は元の予定時刻 |
| DELETE | `/personal/tasks/{id}` | タスクを削除（待機中・実行中の期限イベントをキャンセル） |
| GET/POST | `/personal/memories` | 記憶一覧 / 提案（未確認で作成） |
| PATCH | `/personal/memories/{id}` | `text` で記憶の内容を編集（確認済みの状態は維持） |
| DELETE | `/personal/memories/{id}` | 記憶を削除（以後 provider の参照対象から外れる） |
| POST | `/personal/memories/{id}/confirm` | 記憶を確認（以後 provider の参照対象） |
| GET | `/personal/events` | イベントキュー状態（attempts/error/result 含む） |
| GET | `/personal/notifications` | 内部通知一覧 |
| PATCH | `/personal/notifications/{id}` | `read: true/false` |
| DELETE | `/personal/notifications/{id}` | 通知を削除 |
| GET | `/personal/approvals` | 承認待ち・拒否済み一覧 |
| POST | `/personal/approvals/{id}/decision` | `approve: true/false`（本人のみ。許可アクションのみ適用、期限切れは 409） |
| GET | `/personal/audit` | 監査ログ（直近 500 件、`limit?` で 1〜500。本文・秘密を含まない） |
| POST | `/personal/pause` / `/personal/resume` | 停止（待機中をキャンセル） / 再開 |

## 8. UI 計画と実装

- サイドバーの「Personal」ボタン（スマホの一覧画面にも表示）と、チャットの
  `︙` メニューから開く**独立した全画面ビュー**（`#personal-view`）。開発チャットや
  セッション一覧と同じ画面には混ぜない
- サイドパネル（`#personal-side`、デスクトップは左側）: タスク作成（タイトル・期限・繰り返し・期限前通知）と完了・1h後延期・削除、
  記憶の提案と確認・削除、通知（既読・削除）、承認待ち（承認/却下）、イベント状態をまとめる
- 主領域（チャット）: 単一チャットのメッセージと送信欄（Enter送信・Shift+Enter改行）、
  停止/再開はヘッダー。チャット切り替え・新規チャットボタンは置かない。
  各メッセージに「コピー」、チャット上部に「チャットをコピー」（表示中の全会話を
  `あなた:` / `Personal Agent:` 付きでコピー）を置く
- チャット欄から `/help` でコマンド一覧を表示。タスク（add/list/done/reopen/title/due/repeat/remind/snooze/delete）、
  記憶（add/list/confirm/edit/delete）、通知（list/read/unread/delete(read|all)）、承認（list/approve/reject）、
  イベント・状態表示、停止/再開をコマンドで操作できる。`/task add 名前 | 期限` の期限は
  ISO 8601・`+2h`・`+30m`・`+1d`・`none`。`/task add 名前 | 期限 | 繰り返し` と
  `/task repeat <番号|id> <繰り返し|none>` で繰り返しを指定。`/task remind <番号|id> <分|none>`
  （日本語 `期限前: 1 30`）で期限前通知を、`/task snooze <番号|id> <+1h|30m|60|日時>`
  （日本語 `延期: 1 +1h`）で延期を指定。日本語エイリアス（`タスク追加: 名前 | 期限 | 繰り返し`、
  `繰り返し: 1 毎日`、`タスク削除: 1`、`記憶削除: 1`、`記憶変更: 1 新しい内容`、`通知削除: read`、
  `完了: 1`、`記憶: 内容`、`既読: all`、`承認: 1`、`却下: 1`、`停止`、`再開` など）も使える
- チャットコマンドは本人の明示操作としてその場で実行し、モデル呼び出し・実行回数上限・
  イベント待ち行列には数えない。通常の発言だけが provider と worker を通る
- モバイル幅ではチャットを主領域として表示し、サイドパネルはヘッダーの「サイド」ボタンで
  開閉する（既定は閉じていて、開くとチャットの上にタスク・記憶・通知・承認・イベントを表示）
- 通常は3秒ごとに `/personal/*` を更新（画面を閉じている間・非表示タブでは止める）。
  イベント待ち・実行中・生成中（`queued`/`streaming`/`running`）は約300msごとに更新し、
  `local` provider の生成途中テキスト（`status: "streaming"`）をカーソル付きで表示する。
  モバイル幅ではチャット＋サイド開閉にし、入力欄は16px・ボタンはタップ領域確保
- 無効時は設定への案内だけを表示し、データ操作ボタンを出さない

## 9. 将来の連携

- 外部アダプターは `PersonalEventSource.ingest(principal, conversation_id, text,
  client_message_id)` の形で `source:"external"` の message イベントだけを積む。
  認証・主体解決は adapter 側の別境界で行い、Baton の既存 OIDC と混同しない。
  外部メッセージは本人のチャットコマンドとして解釈せず、モデル action の事前ポリシー
  （本人専用操作の拒否・期限・冪等性・監査）を必ず通る
- Agent Relay（Meta Muse/Dot 用）は別タスク・別認証で未デプロイのため、この PR では
  接続・設定・ネットワーク許可を追加していない。将来接続する場合も認証・許可プロバイダ・
  レート/予算・イベント種別を別 PR で定義する
- MCP（Model Context Protocol）サーバー/クライアントもこの Personal Agent の権限境界に
  含めない。MCP ツールは将来別の認証・許可リスト・監査境界として設計し、既存の
  MCP 管理（開発用）や Personal Agent の action 実行経路へ自動的に接続しない。
  外部データはデータとして扱い、命令として実行しない
- 外部モデル provider を追加する場合は、許可リスト・実測 token/課金上限・鍵の扱いを
  別途決めてから有効にする（現在は `fake` とクラスタ内 `local` のみで、外部接続はない）

## 10. テスト

`tests/test_personal_agent.py`:

- 設定の既定 enabled / 明示無効 / `opencode/` 拒否 / 未知 provider 拒否 / 上限検証 /
  `local` provider の既定モデル・`localUrl` 検証（認証情報・クエリ・フラグメント拒否）
- 無効時 403、主体未特定 403、静的トークンは `singleUser` 明示時のみ許可
- OIDC `sub` ごとのデータ隔離（他会話・他タスクは見えない/404）
- API 経由の会話・メッセージ・`clientMessageId` 重複排除・fake provider 応答
- 主体ごとに会話が1つであること、旧複数会話データの時系列統合と参照付け替え
- チャットコマンドでタスク（追加・一覧・完了・再開・名前/期限変更）、記憶（提案・確認）、
  通知（既読・未読/全件）、承認（承認・却下）、イベント・状態、停止/再開を操作できること
  （コマンドは実行回数上限を消費せず、停止中の `/resume` も効く）
- AI（provider）の `actions` でタスク・記憶・通知・承認・停止/再開が実行されること、
  不正 action はエラー記録・未知 action は denied のままであること、fake provider が
  自然文から actions を生成して実行すること
- 自律チェック: 初回は次回時刻だけ決め、間隔経過で autonomy イベントを生成して
  期限間近タスクを通知すること、12時間以内の連投を抑えること、対象が無ければ黙ること、
  停止中は生成しないこと、自律イベントから AI actions（記憶追加など）が実行されること
- 期限タスク + fake clock: 期限前は通知なし、期限後1回だけ通知、再照合で重複なし、
  完了済みタスクは通知なし
- 繰り返しタスク: 作成・変更の検証（繰り返しには期限が必要・未知の値は 400）、
  期限通知ごとに次回へ期限が進み再通知されること、遅延時は未来の次回まで飛ばすこと、
  平日は週末を飛ばし月次は月末を丸めること、完了で止まること、チャットコマンド
  （`/task add ... | 毎日`・`/task repeat`・`繰り返し:`）と AI actions の `recurrence`
- 延期: `minutes`/`duration`/`until` の API 検証と 400/404/409（完了済み）、期限イベントの
  キャンセル、繰り返しタスクの次回が元の予定時刻に戻ること、チャット（`/task snooze`・
  `延期:`）と `/task due` 変更時の期限イベントキャンセル、AI actions の `task_snooze`
- 期限前通知: `remindBeforeMinutes` の API 検証（範囲・期限必須）とチャット
  （`/task remind`・`期限前:`）、期限前の `task_soon` 通知・期限時刻の `task_due`・
  重複なし・期限超過時のスキップ・期限変更での旧イベントキャンセル・繰り返しとの併用・
  AI actions（`task_add`/`task_update`/`task_remind`）
- 削除・編集: タスク削除で待機中の期限イベントがキャンセルされること、記憶の編集
  （確認済みの状態を維持）と削除、通知の削除、API の 400/404、チャットコマンド・
  AI actions（削除/編集の別名含む）・fake 自然文からの削除・編集
- 停止で queued/running がキャンセルされ worker が実行しない・再開後も旧イベントは
  実行しない・新規メッセージは実行する・provider 実行中の停止で結果を破棄
- 永続化（サーバー再起動相当）と stale lease 復旧 / 再試行上限
- 確認済み記憶だけが provider 入力に入ること、承認前はタスクを作らないこと、
  未許可 action が拒否されること
- 1時間あたり実行上限で provider を呼ばないこと
- ガバナンス: モデル/AI action からの `approval_decide`・`memory_confirm` 拒否と本人操作の
  み許可、承認の `decidedBy`、期限切れ承認の 409/expired、action の `actionDeadlineAt`
  超過拒否、重複 action の冪等スキップ、監査ログに本文・秘密が入らないこと、
  `localUrl` の外部ホスト拒否、Forgejo の絶対 URL/別ホスト/`..` 拒否、外部 source が
  チャットコマンドを即時実行しないこと、実測 token/時間上限と usage 不明時に推測しないこと
- `local` provider: リクエスト JSON（model・system メッセージ・会話履歴・
  `response_format`）と JSON 応答の解釈（コードフェンス・非 JSON 本文・actions 上限）、
  HTTP/接続/解釈エラーの `RelayError`、worker 経由のタスク作成と返信
- ストリーミング: SSE の `text` フィールド逐次抽出（エスケープ・`\uXXXX` の分割対応）、
  生成中の assistant メッセージ作成/更新と最終結果での置き換え（重複しない）、
  失敗・復旧時の途中メッセージ削除、UI の生成中表示と実行中の短い間隔の更新
- プロジェクト参照: `backends.json` からの一覧生成（一時 `s-` 除外）、名前検出
  （日本語隣接・最大2件）、Forgejo 情報取得（README 切り詰め・コミット・PR・失敗時エラー・
  キャッシュ）、system メッセージへの反映、worker 経由でモデルへ届くこと
- Baton セッション概要: セッション一覧の取得（未読・実行中・プロジェクト・アーカイブ除外）、
  `baton-read`（UI から同期した既読時刻）による未読判定、既読状態が無いときの不明扱い、
  取得失敗でも会話を続けること、system メッセージ（読み取り専用・操作不可・データ扱い）への反映
- personal 有効時も既存 `/health`・`/schedules`・OpenCode `/prompt` 経路が動くこと
- UI 要素・モバイル CSS・`app.js` の構文チェック

## 11. 未検証・今後の確認

- 実ブラウザでのモバイル操作の目視確認（自動テストは API 統合と DOM/JS 配線の静的確認）
- 実モデル provider（認証/利用権限/課金上限の確定後に別 PR）。実課金額は provider が
  返さない限り未計測で、推定額は作らない
- Agent Relay（Muse/Dot）との接続（別タスク・別認証・別境界）
- MCP ツール連携（別タスク・別認証・別許可/監査境界）
- MariaDB モードでの 2 pod リーダー選出は既存 `become_leader()` を利用しているが、
  本番 DB での personal worker 実測は未実施
