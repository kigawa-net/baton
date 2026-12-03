# Baton

OpenCode のセッションに、別の端末やスクリプトからプロンプトを送るための小さな HTTP サーバー。

- スマホ・LAN・Tailscale・リバースプロキシ越しにプロンプトを送れる
- `/review` のような定型プロンプトをショートカットとして展開する
- ローカルのファイル・ディレクトリ、URL の内容、サーバーのクリップボードを添付する
- ブラウザ用のチャット UI（セッションの作成・一覧・検索・名前変更・アーカイブ・削除）
- 会話の Markdown（見出し・リスト・コードブロック・表・リンク）をレンダリング
- 発言ごとのコピーと会話全体のコピー
- 実行中の操作の停止（ヘッダーの「停止」ボタン。実行中のみ有効）
- TUI で最後に見たセッションを自動で開く（`?session=ses_...` のリンクで引き継ぎもできる）

OpenCode の共有サービス（`~/.local/state/opencode/service.json`）を Basic 認証で叩くだけで、
追加の依存は Python 3 の標準ライブラリしか使いません。

## インストール

```bash
git clone https://github.com/kigawa-net/baton.git
cd baton
./install.sh
```

`install.sh` は次を行います。

- `baton` を `~/.local/bin/baton` に置く
- `~/.config/baton/` に設定とショートカットのサンプルを置く（既存ファイルは上書きしない）
- `~/.config/systemd/user/baton.service` を置く

起動:

```bash
opencode                     # 先に OpenCode を起動しておく
systemctl --user daemon-reload
systemctl --user enable --now baton
journalctl --user -u baton -f
```

手動で動かす場合:

```bash
baton                        # 127.0.0.1:8788
baton --host 192.168.1.242 --port 8788
python3 baton --help
```

## 設定

`~/.config/baton/baton.json`

```json
{
  "host": "127.0.0.1",
  "port": 8788,
  "directory": "/home/kigawa/dev",
  "token": "",
  "require_email": "",
  "cors": []
}
```

| フィールド | 内容 |
| --- | --- |
| `host` | 待ち受けアドレス。ループバック以外にするなら `token` か `require_email` が必須 |
| `port` | 待ち受けポート（既定 8788） |
| `directory` | 送信先の既定ディレクトリ（セッション作成時にも使う） |
| `token` | API トークン。`X-Prompt-Token` か `Authorization: Bearer` で送る |
| `require_email` | oauth2-proxy の `X-Auth-Request-Email` または `X-Forwarded-Email` を検査する（リバースプロキシ配下用） |
| `cors` | 許可する CORS オリジン（配列） |

- コマンドラインの `--host` / `--port` / `--token` / `--cors` が設定より優先
- 環境変数 `BATON_TOKEN` / `PROMPTD_TOKEN` でもトークンを指定できる
- `OPENCODE_URL` と `OPENCODE_PASSWORD` を**両方**設定したときだけ、その接続先を使う
  （片方だけのときは `service.json`。`OPENCODE_SERVER_PASSWORD` が環境に残っていても、
  共有サービスのパスワードを優先する）
- 旧 `opencode-promptd` の `~/.config/opencode/promptd.json` と
  `prompt-shortcuts.json` も、新パスが無いときだけ読む

## API

認証が必要なときは `X-Prompt-Token: <token>`（または `Authorization: Bearer <token>`）。

### POST /prompt

```bash
curl -s http://127.0.0.1:8788/prompt \
  -H 'Content-Type: application/json' \
  -d '{"text":"/review 認証まわりを重点的に","directory":"/home/kigawa/dev/kigawa-net/infra"}'
```

| フィールド | 内容 |
| --- | --- |
| `text` | 本文。先頭が `/名前` ならショートカットを展開 |
| `directory` | 送信先の作業ディレクトリ（絶対パス） |
| `sessionID` | 送信先セッションを固定 |
| `newSession` | `true` で新しいセッションを作る |
| `files` | パス・`file:` / `data:` / `media:` URI の配列 |
| `urls` | http(s) URL の配列。内容を取得して添付 |
| `clipboard` | `true` でサーバーのクリップボードを本文末尾に追加 |
| `delivery` | `steer` か `queue` |
| `resume` | `false` でエージェントを起動せず受信箱に入れる |
| `model` | `"provider/model"` 形式（新規セッション時） |
| `agent` | エージェント名（新規セッション時） |

ファイル添付の例:

```bash
curl -s http://127.0.0.1:8788/prompt \
  -d '{"text":"この画像のレイアウトを直して","files":["/tmp/screenshot.png"]}'

curl -s http://127.0.0.1:8788/prompt \
  -d '{"text":"この記事を要約して","urls":["https://example.com/article"]}'

curl -s http://127.0.0.1:8788/prompt \
  -d '{"text":"クリップボードのエラーを調べて","clipboard":true}'
```

### セッション管理

```bash
# 作成（directory を省略すると設定の既定ディレクトリ）
curl -s http://127.0.0.1:8788/sessions \
  -d '{"title":"レビュー用","directory":"/home/kigawa/dev/kigawa-net/infra"}'

# 一覧（directory を省略すると全ディレクトリの最近 50 件）
curl -s 'http://127.0.0.1:8788/sessions?limit=20&archived=all&search=infra'

# 名前変更 / アーカイブ / 復元
curl -s -X PATCH http://127.0.0.1:8788/sessions/ses_xxx -d '{"title":"新しい名前"}'
curl -s -X PATCH http://127.0.0.1:8788/sessions/ses_xxx -d '{"archived":true}'

# 削除（子セッションも削除される）
curl -s -X DELETE http://127.0.0.1:8788/sessions/ses_xxx
```

### その他

| メソッド | パス | 内容 |
| --- | --- | --- |
| `GET` | `/` | ブラウザ用チャット UI |
| `GET` | `/health` | 稼働状況と OpenCode への接続状態（認証不要） |
| `GET` | `/shortcuts` | ショートカット一覧 |
| `GET` | `/projects` | プロジェクトの一覧（`order` 付き） |
| `POST` | `/projects/order` | プロジェクトの並び順を保存（`ids`） |
| `GET` | `/sessions` | セッション一覧（`directory`, `project`, `limit`, `search`, `archived=false\|true\|all`） |
| `POST` | `/sessions` | セッション作成（`title`, `directory`, `agent`, `model`） |
| `PATCH` | `/sessions/{id}` | `title` / `archived` の更新 |
| `DELETE` | `/sessions/{id}` | セッション削除 |
| `GET` | `/messages?sessionID=...&limit=20` | 会話の抜粋（user / assistant の本文） |

## プロジェクト（v0.9.0、ツリー表示は v0.9.1、未読表示は v0.10.8）

サイドバーにプロジェクトごとのツリーで表示します。プロジェクト名の横の数がそのセッション数です。更新日時の新しい順に並びます。
- ▶/▼ またはプロジェクト名のクリックで畳む・開く（状態は記憶される）
- プロジェクト名をドラッグして別のプロジェクト名の上/下にドロップすると順番を入れ替え（`~/.config/baton/projects-order.json` に保存）。未指定のものは更新日時の新しい順で後ろに並ぶ
- プロジェクトに属さないセッションは「その他」にまとまる
- 同じパスのプロジェクトが複数あっても1つに束ねて表示する（OpenCode側の重複登録対策、v0.10.70）
- 未読のセッションは太字＋●で表示し、タブタイトルに (●) が付く。開くと既読になる（v0.10.45。見た時点の時刻で既読化）。折りたたんだプロジェクトに未読があればヘッダーに ●件数が出る
- 実行中のセッションはタブタイトルに ▶ が付く。ヘッダーの 🔔 でバックグラウンド通知をオンにすると、タブ非表示中の実行完了・質問到着をブラウザ通知する（v0.10.74。開いているセッションのみ。非表示時は約1分間隔の検知）
- 未回答の質問があるセッションは回答まで未読のままにする（v0.10.53）。開いて見ても既読にならない
- 1つの質問欄に複数質問がある場合は全て表示する（v0.10.54）。リクエストは120秒でタイムアウトし、ボタンが固まらない。同じ呼び出しの複数質問は1枚にまとめて表示する（v0.10.64）
- 検索欄の横の「フラット」にチェックを入れるとプロジェクトのグルーピングを外して一覧表示にする（v0.10.20。設定は記憶される）
- 未読のセッションは各グループ内・フラット表示ともに上に並ぶ（v0.10.21。既読同士の順序は更新日時のまま）。選択肢（未回答の質問）があるセッションは実行中でも一番上に並ぶ（v0.10.69）
- 処理中（実行中）のセッションは一番下に並ぶ（v0.10.25。v0.10.30で未読より下に変更）。順序は選択肢 → 未読 → 既読 → 実行中
| `GET` | `/schedules` | 定期送信の一覧（次回実行つき） |
| `POST` | `/schedules` | 定期送信の作成（`name`, `cron` か `runAt`, `text`, 送信先） |
| `PATCH` | `/schedules/{id}` | 定期送信の更新 |
| `DELETE` | `/schedules/{id}` | 定期送信の削除 |
| `POST` | `/schedules/{id}/run` | 定期送信の今すぐ実行 |
| `POST` | `/sessions/{id}/interrupt` | 実行中の操作を停止 |
| `POST` | `/update/check` | 更新チェック（更新があればインストールして再起動） |

## 自動アップデート（v0.7.0）

Baton は `main` ブランチの更新を定期的に取り込んで自分を更新します。

- 既定で 60 分ごとに `git pull --ff-only origin main` し、変化があれば `~/.local/bin/baton` に配置して再起動する
- 設定（`~/.config/baton/baton.json`）:

```json
{
  "auto_update": true,
  "update_interval_minutes": 60,
  "repo": "/home/kigawa/dev/baton"
}
```

- `auto_update: false` で無効化、`update_interval_minutes` で間隔を変更（分）
- git は対話プロンプトを出さず 60 秒でタイムアウトする。チェック中の再実行は「確認中」と返す
- 判定は「実行中のバージョンとリポジトリのバージョンの差」＋「ファイル内容の差」の両方。結果には内訳（実行中/リポジトリ/ファイル一致）を含める
- チェック中の再実行は「確認中」と返して多重実行を避ける。再起動に失敗した場合はログに残る
- サイドバーのトークン欄にバージョンと自動更新の状態が出る。「更新チェック」で手動実行もできる
- ブラウザ側も自動更新する（v0.7.1）。サーバーのバージョンと食い違うとバナーが出て 3 秒後に再読み込みする。入力中の下書きはセッションごとに保存・復元される

## 設定画面（v0.8.0）

ヘッダーの「⚙」から開きます。送信欄の下に表示されます。

- host / port（変更は再起動後に反映）、既定ディレクトリ、API トークン（空のままなら変更しない）、認証メール、CORS、自動アップデート用リポジトリ・有効/無効・間隔
- 「保存」は再起動不要の項目を即時反映。「保存して再起動」は保存後にサーバーを再起動する
- token の値は返さない（設定済みかだけ表示）
- リポジトリが無い・`git pull` が失敗した場合はスキップしてログに残す（通常運転は続く）
- 判定は「リポジトリのバージョンと実行中のバージョンの差」＋「ファイル内容の差」の両方を見る。インストール済みだが再起動に失敗したままの場合も次のチェックで検出して再起動する

## 定期送信（GUI）

送信欄の「🕐 予約」から登録します。本文を書いてから開くと、その内容で予約できます。

- 「1回だけ」（日時指定）か「繰り返し」（cron＋プリセット）を選ぶ
- 送信先は「いまのセッション」か「新規セッション」
- サイドバーの「定期送信」は一覧のみ。一覧から選ぶと詳細・編集フォームがチャット側（会話の下）に表示される。新規は送信欄の「🕐 予約」から
- Baton 本体が 30 秒ごとに照合して送信する（Baton 起動中のみ有効）。1回きりは実行後に自動で無効化
- 予約のあるセッションは一覧に 🕐 バッジと「次回」を表示（v0.10.71）。複数件は件数を表示
- 保存先は `~/.config/baton/schedules.json`

## セッションの引き継ぎ

- 画面を開くと、**TUI で最後に見たセッション**（`time.viewed` が最新）を自動で開く
- 左の一覧から任意のセッションを選べば、その続きから送れる
- 選択中のセッションは URL に `?session=ses_...` として入る。「リンク」ボタンでコピーでき、
  別の端末やスマホで開くと同じセッションが開く
- 開いたセッションは3秒ごとに自動更新する（v0.10.23。送信しなくても追従する。60分で打ち切り、終了時に最終状態を取り直す）
- APIエラーは2回連続で失敗するとチャット上部の赤帯に表示する（v0.10.44）。成功で自動消去。バックグラウンド更新の失敗も握りつぶさない
- チャット欄で `/run <コマンド>` と送ると選択中セッションのディレクトリで実行し、結果をダイアログ表示する（v0.10.36）。API: `POST /exec {"command","directory?"}`（120秒・64KBまで）
- 送信欄の 📎 か、入力欄へのドラッグ＆ドロップ・貼り付けでファイルを添付できる（v0.10.41、貼り付け対応は v0.10.52）。サーバーに一時保存（50MBまで、24時間超のゴミは自動掃除）してパスを添付欄に足す。送信成功で添付欄は空に戻る（v0.10.67）
- 入力欄の送信履歴（↑/↓で想起）はサーバーに保存する（`~/.config/baton/history.json`、セッションごと100件、v0.10.72）。端末を変えても同じ履歴が使える。初回はブラウザの履歴を自動移行。API: `GET /history?sessionID=`、`POST /history {"sessionID","text"|"entries"}`
- API: `POST /upload`（multipart/form-data）
- エージェントの質問（options付き）はチャット内に選択肢ボタンで表示する（v0.10.27）。選ぶと回答を割り込み送信し、作業を再開させる
- API: `POST /question/answer {"sessionID","callID","label"}`（保留中の質問のみ。回答済み・不明はエラー）
- 選択中のセッションが実行中のときは、ヘッダーに「実行中」、ログ下部に「OpenCode が実行中…」を表示
- 実行中の判定は `/active` 集合に加え、最終 idle より後に run が始まっている（`busy > idle`）場合も含む（v0.10.28）。集合に載らない実行中を取りこぼさない
- さらに開いているセッションはメッセージ内の実行中ツール（sleep待機ループ等）も見る（v0.10.29）。ヘッダー・一覧・停止ボタン・自動更新バーが連動する
- 一覧はカーソルを辿って全件取得する（v0.10.32）。50件で切れていた古い履歴が見えるようになる。上限10ページ
- 会話ログもカーソルを辿って全件取得する（v0.10.72）。100件で見切れていた過去ログが見える。上限3000件・30ページ
- 一覧では5分以内に更新のあった停止中セッションもツール実行中なら実行中扱いにする（v0.10.31）。回答待ちの質問は対象外（未読のまま残す）
- 実行中のセッションへの送信は既定でキュー。すぐ割り込みたいときは送信欄の「割り込む（steer）」を選ぶ（v0.10.66。steer は先に割り込んでから新規送信するため受信箱に溜まらない）

## 定期送信（GUI、v0.5.0）

- サイドバーの「定期送信」から cron 形式で登録。プリセット（毎日 8:00、平日 7:00、毎時 0分、毎週月曜 9:00、15分ごと）あり
- 送信先は「いまのセッション」「新規セッション」「セッションID指定」。有効/無効、編集・削除、「今すぐ実行」対応
- 送信先が実行中のときの動作を選べる（待つ/割り込む/送らない）。「送らない」は受信箱に積まずスキップし、スキップと受信箱の件数が一覧に出る
- Baton 本体が 30 秒ごとに照合して送信（Baton 起動中のみ）。保存先は `~/.config/baton/schedules.json`
- 起動直後に1回即時照合する（v0.10.22）。再起動が発火時刻に重なっても取りこぼさない。二重発火は lastRun ガードで防止
- API: `GET/POST /schedules`、`PATCH/DELETE /schedules/{id}`、`POST /schedules/{id}/run`

## Web ターミナル（v0.10.18）

- ヘッダーの「ターミナル」でサーバー上のシェルを開く（xterm.js 同梱、外部依存なし）
- 開いているセッションのディレクトリで起動する（v0.10.33。未選択時は既定ディレクトリ）。`?dir=` で指定
- 1接続＝1 PTY（`bash -i`）。最大4接続、超過は 1013 で拒否
- 認証は API と同じ（トークン or メール）。ブラウザからは `?token=` で渡す
- 通信は RFC 6455 の最小実装（stdlib のみ）。単発コマンドではなく対話式

## ファイル編集（v0.10.19）

- ヘッダーの「ファイル」で既定ディレクトリ配下を一覧・編集・保存（`../` での脱出は拒否）
- テキストは編集可（50MBまで。NUL バイト入り・大きすぎるファイルはプレビュー表示）。動画・画像・音声は再生プレビュー＋ダウンロード可（v0.10.65）。親ディレクトリは自動作成
- API: `GET /files?path=`、`GET /file?path=`、`GET /raw?path=`（バイナリ再生・ダウンロード用、v0.10.65）、`POST /file {"path","text"}`（`dir` で起点ディレクトリ指定可、v0.10.33。ファイルパネルは選択中セッションのディレクトリを使う）
- ファイルパネルは遅延読み込みのツリー表示（v0.10.34）。ディレクトリを開閉でき、展開状態は再読込後も維持。「上へ」で親ディレクトリに遡れる（v0.10.59）。パス欄に直接入力して移動も可（v0.10.60）。ファイルのパスを入力すると親を開いてそのファイルを表示する（v0.10.65）
- 新規作成（末尾 `/` でディレクトリ）・名前変更・削除に対応（v0.10.40）。API: `POST /file/move {"from","to"}`、`POST /file/mkdir {"path"}`、`DELETE /file?path=`
- 一覧・会話の再描画は内容変化時のみ行う（v0.10.35）。3秒ごとのポーリングでDOMを作り直さない
- 添付ファイルをチャットに表示する（v0.10.42）。画像はサムネイル（クリックで原寸）、動画・音声は再生プレイヤー、それ以外はダウンロードリンク
- ヘッダーの「フォーク」でセッションを分岐する（v0.10.42）。巻き戻しダイアログから「ここから分岐」を選ぶと指定発言以降を別セッションにする（v0.10.58）。各発言のコピー横の「分岐」ボタンでも直接分岐できる（v0.10.67）。履歴を引き継いで別セッションとして続行
- ヘッダーの「モデル」で使うモデルを変更する（v0.10.43）。プロバイダ別の選択肢から選び、以降の応答に適用
- 設定画面で既定モデル（`provider/id`）を指定すると、新規セッション作成時に自動適用される（v0.10.57）。空に戻すとOpenCode既定に戻る
- 送信欄にもモデル選択を追加（v0.10.50）。選択中セッションの現在値を表示し、変更は即時反映
- ヘッダーの「待機」ボタンで送信待ち（受信箱）の一覧・取り消しができる（v0.10.46）。バッジに件数表示
- 詰まった送信待ちは「再送」で割り込み→取り消し→新規送信し直せる（v0.10.61）。送り方（自動/キュー/割り込む）を選べる（v0.10.62）
- ヘッダーの「移動」でセッションを別ディレクトリ（＝別プロジェクト）に移せる（v0.10.55）。候補一覧つき
- 質問には選択肢のほか自由入力でも回答できる（v0.10.55）。回答後は即座に選択肢が閉じる（v0.10.56）
- API: `POST /sessions/{id}/move {"directory"}`
- チャット欄の「巻き戻し」ボタンで会話を途中の発言まで戻せる（v0.10.47）。戻るファイル一覧を確認してから確定
- API: `POST /sessions/{id}/revert/stage {"messageID"}`・`POST /sessions/{id}/revert/commit`・`DELETE /sessions/{id}/revert`
- API: `GET /sessions/{id}/inbox`・`DELETE /sessions/{id}/inbox/{itemID}`・`POST /sessions/{id}/move {"directory"}`。会話取得にも件数（`inbox`）を含める
- API: `POST /sessions/{id}/inbox/resend {"itemID","delivery?"}`
- モデルのリクエスト失敗を赤帯で表示する（v0.10.48。失敗したモデル名つき）。割り込みで殺されたステップ（Step interrupted）は失敗表示しない（v0.10.68）。空セッションのフォークは新規作成にフォールバック
- 新バージョンがあれば無条件で自動再読込する（v0.10.49）。下書き・選択中セッションは復元される
- API: `POST /sessions/{id}/fork {"before"?}`、`GET /attachment?sessionID=&messageID=&index=`、`GET /models`、`GET /sessions/{id}/model`、`POST /sessions/{id}/model {"providerID","id"}`
- `[ラベル](URL "タイトル")` 形式のリンクもクリック可能にした

## ショートカット

`~/.config/baton/shortcuts.json`

```json
{
  "review": {
    "description": "現在の変更をレビューする",
    "text": "現在の作業ツリーの変更をレビューしてください。\n{{args}}"
  }
}
```

- `{{args}}` は `/review 追加の指示` の後ろに置き換わる
- `{{directory}}` は送信先ディレクトリに置き換わる
- ファイルに書いた名前は組み込みの同名ショートカットを上書きする

## リバースプロキシ配下で公開する

`baton.kigawa.net` では、prod クラスタの oauth2-proxy（Keycloak）を経由して
main ホストの Baton に届けている。

```
ブラウザ → Cloudflare → HAProxy Ingress → oauth2-proxy
  → http://192.168.1.242:8788 (Baton)
```

- oauth2-proxy は `--set-xauthrequest`（`X-Auth-Request-Email`）と
  `--pass-user-headers`（既定で `X-Forwarded-Email`）を有効にし、Baton 側は `require_email` で
  どちらかのヘッダーを検査する
- ufw で 8788 に届けるのはリバースプロキシの送信元だけにする
- 直接公開する場合も `token` を必ず設定する

## 開発

```bash
python3 -m unittest discover -s tests -v
```

依存はありません。Python 3.10 以降を想定しています。
