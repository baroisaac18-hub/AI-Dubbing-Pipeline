"""tests/unit/test_cards_and_lines.py — S3 切分与 S4 判定的纯逻辑测试。

不需要 ffmpeg / tesseract / 网络，CI 可直接跑。
运行：python tests/unit/test_cards_and_lines.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

tmp = Path(tempfile.mkdtemp(prefix="dubunit_"))
os.environ["DUB_WORK"] = str(tmp / "work")
os.environ["DUB_OUT"] = str(tmp / "out")
os.environ["DUB_ROOT"] = str(ROOT)

import config as C  # noqa: E402
sys.path.insert(0, str(ROOT / "skills" / "subtitle-processing"))
sys.path.insert(0, str(ROOT / "skills" / "arabic-localization"))
import cards as CARD  # noqa: E402
import localize as LOC  # noqa: E402

ok, fail = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {extra}")


# ---------------------------------------------------------------- S3
raw = [
    {"start": 0.5, "end": 2.0, "text": "你为什么找我妈要200万", "score": 0.92},
    {"start": 2.1, "end": 4.0, "text": "因为我是债主", "score": 0.90},
    {"start": 4.2, "end": 5.0, "text": "剧情纯属虚构", "score": 0.88},
    {"start": 5.2, "end": 5.6, "text": "嗯", "score": 0.80},
    {"start": 6.0, "end": 14.0, "text": "这是一句非常长的台词需要被切分成多张卡片以便展示", "score": 0.91},
]
C.F_OCR.parent.mkdir(parents=True, exist_ok=True)
C.F_OCR.write_text(json.dumps(raw, ensure_ascii=False))

print("[unit] S3 字幕卡切分")
CARD.main()
cards = json.loads(C.F_CARDS.read_text())["cards"]
check("长卡被切分", len([c for c in cards if c["start"] >= 5.9]) >= 2)
check("每卡不超限",
      all(c["dur"] <= C.CARDS["max_card_sec"] + 2 * C.CARDS["pad_sec"] + 0.01 for c in cards))
check("ID 唯一", len({c["id"] for c in cards}) == len(cards))
check("ID 格式 C###", all(c["id"].startswith("C") and c["id"][1:].isdigit() for c in cards))
check("按时间排序", [c["start"] for c in cards] == sorted(c["start"] for c in cards))
check("文本非空", all(c["text"] for c in cards))

# ---------------------------------------------------------------- S4
print("[unit] S4 判定逻辑")
check("免责声明不可配音", LOC.is_dubtable("剧情纯属虚构") is False)
check("过短句不可配音", LOC.is_dubtable("嗯") is False)
check("正常台词可配音", LOC.is_dubtable("因为我是债主") is True)

ok1, r1 = LOC.ratio_ok("因为我是债主", "لأنني الدائن")
check("长度比合理(≈2.0)", ok1 is True, f"ratio={r1}")
ok1b, r1b = LOC.ratio_ok("因为我是债主", "لأنني الدائن، وأنا أقرر المبلغ لوحدي.")
check("长度比过长被拒", ok1b is False, f"ratio={r1b}")
ok2, r2 = LOC.ratio_ok("因为我是债主", "لا")
check("长度比过短被拒", ok2 is False, f"ratio={r2}")
ok3, r3 = LOC.ratio_ok("好", "هذه جملة طويلة جدا وغير مناسبة إطلاقا للمدة")
check("极短中文+长阿语被拒", ok3 is False, f"ratio={r3}")

# 缺译场景
C.LINES["trans_file"].write_text(
    "C001\tلماذا تطلب من أمي مليونين؟\nC002\tلأنني الدائن\n", encoding="utf-8"
)
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
need = [l for l in lines if l["dubtable"]]
ready = [l for l in lines if l["ready"]]
check("缺译导致非零退出", rc != 0)
check("就绪少于需配音", len(ready) < len(need), f"{len(ready)}/{len(need)}")
check("缺译句 ready=False",
      all(not l["ready"] for l in lines if l["dubtable"] and not l["ar"]))
check("不可配音句不进 ready",
      all(not l["ready"] for l in lines if not l["dubtable"]))

print(f"\n[unit] 通过 {ok} / 失败 {fail}")
sys.exit(0 if fail == 0 else 1)