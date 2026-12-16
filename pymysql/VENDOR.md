# 同梱している pymysql

PyMySQL 1.2.4（MIT）をそのまま同梱しています。baton はキャッシュを MariaDB に
保存するためだけに使い、他には使いません。

- 出典: https://pypi.org/project/PyMySQL/ （`pymysql-1.2.4-py3-none-any.whl` を展開）
- ライセンス: ディレクトリ直下の `LICENSE`（MIT）
- 更新方法: 新しい wheel を展開してこのディレクトリを丸ごと置き換える
  （`__init__.py` の内容が変われば、自動更新が配置し直します）
