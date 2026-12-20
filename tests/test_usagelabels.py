"""USAGE_LABELS の各キーは、必ず実装側（usageRecord の呼び出し）と対になっている。

逆に言うと、ラベルだけあって実装が無いキーは「0回」の原因を作らずに済む。
（2026-12-20 の監査で、ラベル81件のうち13件が実装側に存在しないことが分かった。
  これらは監査の「0回」リストに出て削除候補に見えたが、未使用ではなく未実装だった。）
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")

BLOCK = re.search(r"const USAGE_LABELS = \{.*?\n\};", SOURCE, re.S)
LABELS_BLOCK = BLOCK.group(0)
LABELS = dict(re.findall(r'"(ui:[a-z0-9-]+)": "([^"]*)"', LABELS_BLOCK))
REST = SOURCE.replace(LABELS_BLOCK, "")

# 記録経路: (1) キーの文字列が実装側に現れる、(2) id ループのリストに生の id がある。
ID_LOOPS = re.findall(r"for \(const id of \[(.*?)\]\)", REST, re.S)
LOOP_IDS = {i for lst in ID_LOOPS for i in re.findall(r'"([a-z0-9-]+)"', lst)}


class UsageLabelTest(unittest.TestCase):
    def test_labels_have_recording_path(self):
        ghosts = []
        for key in LABELS:
            if f'"{key}"' in REST:
                continue  # 直接・変数経由の呼び出し、引数として渡る場合
            if key[3:] in LOOP_IDS:
                continue  # id ループ（"ui:" + id）
            ghosts.append(key)
        self.assertEqual(
            ghosts, [],
            "USAGE_LABELS に、実装側に usageRecord の呼び出しが無いキーがある: "
            + ", ".join(f"{k}({LABELS[k]})" for k in ghosts),
        )

    def test_labels_are_unique(self):
        self.assertEqual(len(LABELS), len(re.findall(r'"(ui:[a-z0-9-]+)"', LABELS_BLOCK)))


if __name__ == "__main__":
    unittest.main()
