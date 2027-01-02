# Coder + IntelliJ の設定（レビュー用）

Coder を標準のセッション実行環境にし、Baton の「IntelliJで開く」から
本人の Coder アカウントで workspace を開くための設定一式です。
**このディレクトリの内容はまだ本番に適用していません**（テンプレート登録・
baton の設定・シークレット登録・イメージ更新は別途承認してから行います）。

## 構成

- `baton-workspace/main.tf`: Baton のセッション専用 Coder workspace 用テンプレート
  - OpenCode サーバー（sst/opencode 2.5.1、`opencode-backend` と同じ版・sha256）を 4096 番で起動し、
    `opencode` という slug のアプリとして **owner 共有**で公開
  - パスワードは rich parameter `opencode-password`（Baton の `passwordParameter`）
  - IntelliJ の初期フォルダーは rich parameter `project-directory`（Baton の `folderParameter`）
  - `registry.coder.com/coder/jetbrains/coder` 1.4.1 を組み込み、`default = ["IU"]`（IntelliJ IDEA）
  - 作業ツリー `/home/kigawa`（既定 20GiB, `rook-ceph-rbd`）と
    OpenCode の data/state `/data/opencode`（既定 2GiB, `rook-ceph-rbd-ssd`）を別 PVC で永続化
    （10 ワークスペース保持でも 200GiB + 20GiB。容量はパラメータで増やせる）
  - CPU/メモリの上限は既定 4 コア / 8GiB（JetBrains 推奨。パラメータで変更可）
  - 起動スクリプトは Baton の seed 完了マーカー `/data/opencode/.seeded` を待ち、
    30 秒以内に seed できない場合は OpenCode を起動せず失敗する（fail closed）
- `baton-coder.example.json`: `baton.json` にマージする coder 設定の例
  （トークンは含めません）

## 1. Coder テンプレート

```bash
coder login https://coder.kigawa.net
coder templates push baton --directory examples/coder/baton-workspace -y
coder templates edit baton --default-ttl 24h --activity-bump 1h --allow-user-autostop true -y
```

`activity-bump 1h` で、IDE/SSH の接続 activity がある間は自動停止までの時間が
延びます（Coder 側の activity-aware autostop）。Baton は専用 Coder workspace を
idle 停止しません（`sessionPod` の Coder workspace はコールドスタート対象外）。
既存の `kubernetes` / `keruta` テンプレートの設定（default_ttl 24h・activity_bump 1h）と
同じ値です。

### 自動登録

`baton-workspace/` の変更が main に入ると、`.github/workflows/coder-template.yml` が
`terraform validate` のあとに登録します（手動の `coder login` は不要）。

- 登録は Forgejo Actions だけで動く。GitHub では確認（validate）だけ
- 有効な版と同じ内容なら何もしない。遅れて動いた古い CI は、新しい版を巻き戻さない
- Forgejo の Secret `CODER_TEMPLATE_TOKEN` が無い間は、登録せずに成功で終わる
- トークンは baton のものと分け、スコープは `coder:templates.author`・`user:read`・
  `organization:read` の3つ（Coder v2.40.3 のローカル環境で確認）。
  期限が切れると登録が失敗するので、作り直して Secret を更新する
- 既存の workspace は自動では新しい版にならない。`coder templates edit` の設定も対象外

## 2. Baton の設定（本番適用は別途）

`baton.json`（DB モードでは `baton` の config アセット）に `baton-coder.example.json` の
内容をマージします。

```json
{
  "coder": {
    "url": "https://coder.kigawa.net",
    "user": "kigawa",
    "template": "baton",
    "app": "opencode",
    "passwordParameter": "opencode-password",
    "folderParameter": "project-directory"
  },
  "sessionPods": {
    "provider": "coder"
  }
}
```

- **Coder のセッショントークンは JSON に書きません。** 既存のシークレットの仕組みで
  `coder-token`（backend は `main`）として保存します（MCP の `put_secret`、
  `name: "coder-token"`、backend 省略＝main）。baton は毎回このシークレットを読みます。
  トークンのスコープは Baton に必要な最小限（`coder:workspaces.create` と
  `coder:workspaces.access`。テンプレート更新用の author 権限は付けません）。
- `user` は Coder の workspace owner（`kigawa`）。異なる owner の workspace は
  「IntelliJで開く」で 409 になり開きません。
- `passwordParameter` / `folderParameter` は `baton-workspace/main.tf` の
  rich parameter 名と一致させます。

## 3. Baton イメージ

`Dockerfile` で `coder` CLI（`ARG CODER_VERSION=v2.40.3`、Coder サーバーと同版）を
`/usr/local/bin/coder` にインストールするようにしました。baton は Coder workspace 内での
ディレクトリ作成・git clone・ターミナル・seed に `coder ssh` を使うため、
この CLI が必要です。

## 4. 適用後の確認（未実施）

1. `GET /backends` の `sessionProvider` が `coder` になること。
2. 新規セッション作成で `s-<8桁>` の専用 Coder workspace が作られ、
   `backends.json` に `coder` ブロック（`workspace` / `workspaceId`）付きで登録されること。
3. `GET /sessions/<id>/intellij` が `https://coder.kigawa.net/@kigawa/<workspace>` を返し、
   トークンを含まないこと。
4. 作業ディレクトリに未追跡ファイルを作り、Coder 画面の JetBrains Toolbox → IntelliJ IDEA で
   閲覧・編集できること、OpenCode 側から読み返せること、workspace を stop/resume しても
   ファイルが残ること。

実 Coder template の起動・JetBrains Toolbox の実機起動・IDE 側での未コミット変更の確認は、
本番テンプレート登録と本人の Coder ログインが必要なため未検証です。
