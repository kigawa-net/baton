# Baton のセッション専用 Coder workspace 用テンプレート。
#
# - OpenCode サーバー（sst/opencode 2.5.1。opencode-backend イメージと同じ版・sha256）を
#   4096 番で起動し、slug `opencode` の coder_app として公開する（share=owner）。
# - OpenCode のパスワードは Baton が生成し、rich parameter `opencode-password` で渡す。
# - IDE の初期フォルダーは rich parameter `project-directory`（Baton の folderParameter）。
# - JetBrains Toolbox 公式 module を組み込み、Coder の画面から IntelliJ IDEA (IU) を開ける。
# - 作業ツリー（/home/kigawa）と OpenCode の data/state（/data/opencode）は別 PVC で永続化する。
# - 自動停止は Coder 側の activity bump に任せる。Baton は専用 Coder workspace を
#   idle 停止しない（IDE/SSH 接続を Baton 側では検出できないため）。
terraform {
  required_providers {
    coder = {
      source = "coder/coder"
    }
    kubernetes = {
      source = "hashicorp/kubernetes"
    }
  }
}

provider "coder" {}

variable "namespace" {
  type        = string
  description = "Coder workspace を作る Kubernetes namespace"
  default     = "kigawa-coder-guest"
}

variable "workspace_storage_class" {
  type    = string
  default = "rook-ceph-rbd"
}

variable "data_storage_class" {
  type    = string
  default = "rook-ceph-rbd-ssd"
}

variable "workspace_image" {
  type    = string
  default = "codercom/enterprise-base:ubuntu"
}

variable "opencode_version" {
  type    = string
  default = "2.5.1"
}

variable "opencode_sha256" {
  type = string
  # 2.5.1 の opencode-linux-x64.tar.gz（opencode-backend の Dockerfile と同じ値）。
  default = "44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def"
}

data "coder_workspace" "me" {}
data "coder_workspace_owner" "me" {}

data "coder_parameter" "cpu" {
  name         = "cpu"
  display_name = "CPU"
  description  = "The number of CPU cores"
  type         = "number"
  default      = "4"
  icon         = "/icon/memory.svg"
  mutable      = true
  validation {
    min = 2
    max = 8
  }
}

data "coder_parameter" "memory" {
  name         = "memory"
  display_name = "Memory"
  description  = "The amount of memory in GB"
  type         = "number"
  default      = "8"
  icon         = "/icon/memory.svg"
  mutable      = true
  validation {
    min = 4
    max = 16
  }
}

data "coder_parameter" "workspace_disk_size" {
  name         = "workspace-disk-size"
  display_name = "Workspace disk size"
  description  = "作業ツリー（/home/kigawa）の PVC サイズ (GiB)"
  type         = "number"
  default      = "20"
  icon         = "/emojis/1f4be.png"
  mutable      = false
  validation {
    min = 10
    max = 200
  }
}

data "coder_parameter" "data_disk_size" {
  name         = "data-disk-size"
  display_name = "Data disk size"
  description  = "OpenCode の data/state（/data/opencode）の PVC サイズ (GiB)"
  type         = "number"
  default      = "2"
  icon         = "/emojis/1f4be.png"
  mutable      = false
  validation {
    min = 1
    max = 50
  }
}

data "coder_parameter" "project_directory" {
  name         = "project-directory"
  display_name = "Project directory"
  description  = "IntelliJ IDEA で開く作業ディレクトリ（Baton の coder.folderParameter）"
  type         = "string"
  default      = "/home/kigawa/dev"
  mutable      = false
}

data "coder_parameter" "opencode_password" {
  name         = "opencode-password"
  display_name = "OpenCode password"
  description  = "OpenCode サーバーの Basic 認証パスワード（Baton の coder.passwordParameter）"
  type         = "string"
  mutable      = false
}

resource "coder_agent" "main" {
  os             = "linux"
  arch           = "amd64"
  startup_script = <<-EOT
    set -eu

    mkdir -p /home/kigawa/.config /home/kigawa/.local/bin /home/kigawa/.local/state \
      /data/opencode/config /data/opencode/state/pods/${data.coder_workspace.me.name} \
      /data/opencode/opencode
    ln -sfn /data/opencode/config /home/kigawa/.config/opencode
    ln -sfn /data/opencode/state /home/kigawa/.local/state/opencode
    if [ -s /data/opencode/state/pods/${data.coder_workspace.me.name}/gitconfig ]; then
      ln -sfn /data/opencode/state/pods/${data.coder_workspace.me.name}/gitconfig /home/kigawa/.gitconfig || true
    fi

    if [ ! -x /home/kigawa/.local/bin/opencode ]; then
      curl -fsSL -o /tmp/opencode.tgz \
        "https://github.com/sst/opencode/releases/download/v${var.opencode_version}/opencode-linux-x64.tar.gz"
      echo "${var.opencode_sha256}  /tmp/opencode.tgz" | sha256sum -c -
      mkdir -p /tmp/oc
      tar -xzf /tmp/opencode.tgz -C /tmp/oc
      install -m 755 "$(find /tmp/oc -name opencode -type f | head -n1)" /home/kigawa/.local/bin/opencode
      rm -rf /tmp/oc /tmp/opencode.tgz
    fi

    printf '%s\n' \
      '#!/bin/sh' \
      'pkill -x opencode 2>/dev/null || true' \
      'cd /home/kigawa/dev 2>/dev/null || cd /home/kigawa' \
      'nohup /home/kigawa/.local/bin/opencode serve --hostname 0.0.0.0 --port 4096 >>/data/opencode/opencode.log 2>&1 &' \
      > /home/kigawa/.local/bin/start-opencode.sh
    chmod 755 /home/kigawa/.local/bin/start-opencode.sh
    i=0
    while [ ! -e /data/opencode/.seeded ]; do
      if [ "$i" -ge 30 ]; then
        echo "OpenCode seed marker not found: /data/opencode/.seeded" >&2
        exit 1
      fi
      sleep 1
      i=$((i+1))
    done
    # 既存 k8s pod と同じく seed 済みの GitHub 認証（gh/hosts.yml）で private repo を
    # clone できるようにする。workspace には gh CLI が無いので git credential helper を置く。
    echo 'IyEvYmluL3NoCnNldCAtZXUKaG9zdHM9IiR7R0hfSE9TVFNfRklMRTotL2RhdGEvb3BlbmNvZGUvY29uZmlnL2doL2hvc3RzLnltbH0iCmNhc2UgIiR7MTotfSIgaW4KICBnZXQpCiAgICB1c2VyPSQoYXdrICcvXltbOnNwYWNlOl1dK1tBLVphLXowLTlfLV0rOltbOnNwYWNlOl1dKiQvIHt1PSQxOyBzdWIoIjokIiwiIix1KX0gL29hdXRoX3Rva2VuOi8ge3ByaW50IHU7IGV4aXR9JyAiJGhvc3RzIiAyPi9kZXYvbnVsbCB8fCB0cnVlKQogICAgdG9rZW49JChhd2sgJy9vYXV0aF90b2tlbjovIHtwcmludCAkMjsgZXhpdH0nICIkaG9zdHMiIDI+L2Rldi9udWxsIHx8IHRydWUpCiAgICBbIC1uICIkdG9rZW4iIF0gfHwgZXhpdCAxCiAgICBwcmludGYgJ3VzZXJuYW1lPSVzXG5wYXNzd29yZD0lc1xuJyAiJHt1c2VyOi14LWFjY2Vzcy10b2tlbn0iICIkdG9rZW4iCiAgICA7OwogIHN0b3JlfGVyYXNlKSA7Owplc2FjCg==' \
      | base64 -d > /home/kigawa/.local/bin/git-credential-gh
    chmod 700 /home/kigawa/.local/bin/git-credential-gh
    if [ -s /data/opencode/config/gh/hosts.yml ]; then
      git config --global --replace-all credential.https://github.com.helper ""
      git config --global --add credential.https://github.com.helper "!/home/kigawa/.local/bin/git-credential-gh"
      git config --global --replace-all credential.https://gist.github.com.helper ""
      git config --global --add credential.https://gist.github.com.helper "!/home/kigawa/.local/bin/git-credential-gh"
    fi
    # pgrep/pkill の -f は使わない。この script 自身が上の printf に起動コマンドの
    # 文字列を含むため、自分に一致して「起動済み」と誤る・自分を止めてしまう。
    if ! pgrep -x opencode >/dev/null 2>&1; then
      /home/kigawa/.local/bin/start-opencode.sh
    fi
  EOT
}

resource "coder_app" "opencode" {
  agent_id     = coder_agent.main.id
  slug         = "opencode"
  display_name = "OpenCode"
  icon         = "/icon/terminal.svg"
  url          = "http://localhost:4096"
  subdomain    = false
  share        = "owner"
}

module "jetbrains" {
  count    = data.coder_workspace.me.start_count
  source   = "registry.coder.com/coder/jetbrains/coder"
  version  = "1.4.1"
  agent_id = coder_agent.main.id
  folder   = data.coder_parameter.project_directory.value
  default  = ["IU"]
}

resource "kubernetes_persistent_volume_claim" "workspace" {
  metadata {
    name      = "coder-${data.coder_workspace.me.id}-workspace"
    namespace = var.namespace
    labels = {
      "app.kubernetes.io/name"     = "coder-pvc"
      "app.kubernetes.io/instance" = "coder-pvc-${data.coder_workspace.me.id}"
      "app.kubernetes.io/part-of"  = "coder"
      "com.coder.resource"         = "true"
      "com.coder.workspace.id"     = data.coder_workspace.me.id
      "com.coder.workspace.name"   = data.coder_workspace.me.name
      "com.coder.user.id"          = data.coder_workspace_owner.me.id
      "com.coder.user.username"    = data.coder_workspace_owner.me.name
    }
    annotations = {
      "com.coder.user.email" = data.coder_workspace_owner.me.email
    }
  }
  wait_until_bound = false
  spec {
    access_modes       = ["ReadWriteOnce"]
    storage_class_name = var.workspace_storage_class
    resources {
      requests = {
        storage = "${data.coder_parameter.workspace_disk_size.value}Gi"
      }
    }
  }
}

resource "kubernetes_persistent_volume_claim" "data" {
  metadata {
    name      = "coder-${data.coder_workspace.me.id}-data"
    namespace = var.namespace
    labels = {
      "app.kubernetes.io/name"     = "coder-pvc"
      "app.kubernetes.io/instance" = "coder-pvc-${data.coder_workspace.me.id}-data"
      "app.kubernetes.io/part-of"  = "coder"
      "com.coder.resource"         = "true"
      "com.coder.workspace.id"     = data.coder_workspace.me.id
      "com.coder.workspace.name"   = data.coder_workspace.me.name
      "com.coder.user.id"          = data.coder_workspace_owner.me.id
      "com.coder.user.username"    = data.coder_workspace_owner.me.name
    }
    annotations = {
      "com.coder.user.email" = data.coder_workspace_owner.me.email
    }
  }
  wait_until_bound = false
  spec {
    access_modes       = ["ReadWriteOnce"]
    storage_class_name = var.data_storage_class
    resources {
      requests = {
        storage = "${data.coder_parameter.data_disk_size.value}Gi"
      }
    }
  }
}

resource "kubernetes_deployment" "main" {
  count = data.coder_workspace.me.start_count
  depends_on = [
    kubernetes_persistent_volume_claim.workspace,
    kubernetes_persistent_volume_claim.data,
  ]
  wait_for_rollout = false
  metadata {
    name      = "coder-${data.coder_workspace.me.id}"
    namespace = var.namespace
    labels = {
      "app.kubernetes.io/name"     = "coder-workspace"
      "app.kubernetes.io/instance" = "coder-workspace-${data.coder_workspace.me.id}"
      "app.kubernetes.io/part-of"  = "coder"
      "com.coder.resource"         = "true"
      "com.coder.workspace.id"     = data.coder_workspace.me.id
      "com.coder.workspace.name"   = data.coder_workspace.me.name
      "com.coder.user.id"          = data.coder_workspace_owner.me.id
      "com.coder.user.username"    = data.coder_workspace_owner.me.name
    }
    annotations = {
      "com.coder.user.email" = data.coder_workspace_owner.me.email
    }
  }

  spec {
    replicas = 1
    selector {
      match_labels = {
        "app.kubernetes.io/name"     = "coder-workspace"
        "app.kubernetes.io/instance" = "coder-workspace-${data.coder_workspace.me.id}"
        "app.kubernetes.io/part-of"  = "coder"
        "com.coder.resource"         = "true"
        "com.coder.workspace.id"     = data.coder_workspace.me.id
        "com.coder.workspace.name"   = data.coder_workspace.me.name
        "com.coder.user.id"          = data.coder_workspace_owner.me.id
        "com.coder.user.username"    = data.coder_workspace_owner.me.name
      }
    }
    strategy {
      type = "Recreate"
    }

    template {
      metadata {
        labels = {
          "app.kubernetes.io/name"     = "coder-workspace"
          "app.kubernetes.io/instance" = "coder-workspace-${data.coder_workspace.me.id}"
          "app.kubernetes.io/part-of"  = "coder"
          "com.coder.resource"         = "true"
          "com.coder.workspace.id"     = data.coder_workspace.me.id
          "com.coder.workspace.name"   = data.coder_workspace.me.name
          "com.coder.user.id"          = data.coder_workspace_owner.me.id
          "com.coder.user.username"    = data.coder_workspace_owner.me.name
        }
      }
      spec {
        security_context {
          run_as_user     = 1000
          run_as_group    = 1000
          fs_group        = 1000
          run_as_non_root = true
        }

        container {
          name              = "dev"
          image             = var.workspace_image
          image_pull_policy = "IfNotPresent"
          command           = ["sh", "-c", coder_agent.main.init_script]
          security_context {
            run_as_user  = "1000"
            run_as_group = "1000"
          }
          env {
            name  = "CODER_AGENT_TOKEN"
            value = coder_agent.main.token
          }
          env {
            name  = "HOME"
            value = "/home/kigawa"
          }
          env {
            name  = "XDG_DATA_HOME"
            value = "/data/opencode"
          }
          env {
            name  = "XDG_STATE_HOME"
            value = "/data/opencode/state/pods/${data.coder_workspace.me.name}"
          }
          env {
            name  = "OPENCODE_SERVER_PASSWORD"
            value = data.coder_parameter.opencode_password.value
          }
          resources {
            requests = {
              "cpu"    = "250m"
              "memory" = "1Gi"
            }
            limits = {
              "cpu"    = "${data.coder_parameter.cpu.value}"
              "memory" = "${data.coder_parameter.memory.value}Gi"
            }
          }
          volume_mount {
            mount_path = "/home/kigawa"
            name       = "workspace"
            read_only  = false
          }
          volume_mount {
            mount_path = "/data/opencode"
            name       = "data"
            read_only  = false
          }
        }

        volume {
          name = "workspace"
          persistent_volume_claim {
            claim_name = kubernetes_persistent_volume_claim.workspace.metadata.0.name
            read_only  = false
          }
        }
        volume {
          name = "data"
          persistent_volume_claim {
            claim_name = kubernetes_persistent_volume_claim.data.metadata.0.name
            read_only  = false
          }
        }

        affinity {
          pod_anti_affinity {
            preferred_during_scheduling_ignored_during_execution {
              weight = 1
              pod_affinity_term {
                topology_key = "kubernetes.io/hostname"
                label_selector {
                  match_expressions {
                    key      = "app.kubernetes.io/name"
                    operator = "In"
                    values   = ["coder-workspace"]
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
