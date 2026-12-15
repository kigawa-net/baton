FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg git less procps tzdata \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 baton

# baton の「設定 → 接続先 → Pod」とターミナルは kubectl を使う。
# k8s では in-cluster の ServiceAccount（opencode/baton/rbac.yaml）で動かす。
ARG KUBECTL_VERSION=v1.30.14
RUN curl -fsSLo /usr/local/bin/kubectl \
        "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
    && chmod 0755 /usr/local/bin/kubectl

WORKDIR /app
COPY baton /usr/local/bin/baton
# DB モード（設定・状態を MariaDB に置く）で使う。無くてもファイルモードで動く。
RUN chmod +x /usr/local/bin/baton \
    && pip install --no-cache-dir "PyMySQL==1.1.1"

USER baton
EXPOSE 8788
ENTRYPOINT ["baton"]
