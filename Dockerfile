FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1

# DB モード（MariaDB）に必要。install.sh は同梱の pymysql をコピーするが、
# イメージには無く DB 設定があると起動時に落ちるためイメージへ入れる。
RUN pip install --no-cache-dir pymysql

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg git \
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

# コールドスタート（pod の起動・停止）が kubectl を呼ぶ。クラスタ(v1.30)に合わせる。
ARG KUBECTL_VERSION=v1.30.14
RUN arch="$(dpkg --print-architecture)" \
    && curl -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl" \
    && echo "$(curl -fsSL "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl.sha256")  /usr/local/bin/kubectl" | sha256sum -c - \
    && chmod +x /usr/local/bin/kubectl

WORKDIR /app
COPY baton /usr/local/bin/baton
RUN chmod +x /usr/local/bin/baton

USER baton
EXPOSE 8788
ENTRYPOINT ["baton"]
