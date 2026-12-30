"""tests/quality/test_stage_contracts.py — 四个阶段契约的反向测试。

qc.schema.json 在 test_gates.py 里已经有反向用例；probe / ocr / cards / lines
原来只有"好数据能过"，没有一条证明它们会拒绝坏数据。校验器只证明接受，
等于没有契约。

每份契约一个合法样本，加若干条必须被拒的变形，断言错误里点到具体字段。

运行：python tests/quality/test_stage_contracts.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pipeline.validators import validate as V  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="dubcontract_"))
ok, fail = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {extra}")


def errs_of(obj, schema: str) -> list[str]:
    p = tmp / f"{schema}.{abs(hash(json.dumps(obj, sort_keys=True)))}.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return V.check_file(p, schema)


def expect_ok(label: str, obj, schema: str) -> None:
    e = errs_of(obj, schema)
    check(f"{label} 通过", e == [], str(e[:2]))


def expect_reject(label: str, obj, schema: str, needle: str) -> None:
    e = errs_of(obj, schema)
    check(f"{label} 被拒", any(needle in x for x in e), str(e[:3]))


# ---------------------------------------------------------------- probe
print("[contracts] probe.schema.json")
PROBE = {
    "src": "source.mp4",
    "source_sha256": "a" * 64,
    "source_size_bytes": 12_345_678,
    "duration": 42.5,
    "video": {"codec": "h264", "width": 1440, "height": 1920, "fps": 30.0, "pix_fmt": "yuv420p"},
    "audio": {"codec": "aac", "sample_rate": 44100, "channels": 2},
    "is_target_size": False,
}
expect_ok("完整 probe", PROBE, "probe.schema.json")
expect_ok("无音轨 probe", dict(PROBE, audio=None), "probe.schema.json")
expect_reject("缺 source_sha256 的 probe", {k: v for k, v in PROBE.items()
                                             if k != "source_sha256"},
              "probe.schema.json", "source_sha256")
expect_reject("指纹不是 64 位十六进制", dict(PROBE, source_sha256="abc"),
              "probe.schema.json", "pattern")
expect_reject("宽度为 0", dict(PROBE, video=dict(PROBE["video"], width=0)),
              "probe.schema.json", "minimum")
expect_reject("缺 video", {k: v for k, v in PROBE.items() if k != "video"},
              "probe.schema.json", "video")

# ---------------------------------------------------------------- ocr
print("\n[contracts] ocr.schema.json")
OCR = [{"start": 1.0, "end": 2.6, "text": "台词", "score": 0.92}]
expect_ok("完整 ocr", OCR, "ocr.schema.json")
expect_reject("缺 score 的条目", [{"start": 1.0, "end": 2.6, "text": "台词"}],
              "ocr.schema.json", "score")
expect_reject("score 超过 1", [dict(OCR[0], score=1.5)], "ocr.schema.json", "maximum")
expect_reject("start 为负", [dict(OCR[0], start=-1.0)], "ocr.schema.json", "minimum")
expect_reject("顶层不是数组", {"items": OCR}, "ocr.schema.json", "类型")

# ---------------------------------------------------------------- cards
print("\n[contracts] cards.schema.json")
CARDS = {
    "cards": [{"id": "C001", "start": 0.4, "end": 2.0, "dur": 1.6, "text": "台词"}],
    "stats": {"count": 1, "total_text_chars": 2, "total_speech_sec": 1.6, "avg_dur": 1.6},
}
expect_ok("完整 cards", CARDS, "cards.schema.json")
expect_reject("卡片 ID 不带 C 前缀", dict(CARDS, cards=[dict(CARDS["cards"][0], id="001")]),
              "cards.schema.json", "pattern")
expect_reject("缺 stats", {k: v for k, v in CARDS.items() if k != "stats"},
              "cards.schema.json", "stats")
expect_reject("stats 缺 count", dict(CARDS, stats={"total_text_chars": 2}),
              "cards.schema.json", "count")
expect_reject("dur 为负", dict(CARDS, cards=[dict(CARDS["cards"][0], dur=-0.1)]),
              "cards.schema.json", "minimum")

# ---------------------------------------------------------------- lines
print("\n[contracts] lines.schema.json")
LINE = {
    "id": "C001", "start": 0.4, "end": 2.0, "dur": 1.6,
    "zh": "台词", "ar": "ترجمة", "ratio": 2.0, "dubtable": True,
    "ratio_ok": True, "ready": True,
}
expect_ok("完整 lines", [LINE], "lines.schema.json")
expect_ok("空 lines（无台词也合法）", [], "lines.schema.json")
expect_reject("ready 非布尔", [dict(LINE, ready="yes")], "lines.schema.json", "ready")
expect_reject("缺 dubtable", [{k: v for k, v in LINE.items() if k != "dubtable"}],
              "lines.schema.json", "dubtable")
expect_reject("ratio 为负", [dict(LINE, ratio=-1.0)], "lines.schema.json", "minimum")
expect_reject("缺 id", [{k: v for k, v in LINE.items() if k != "id"}],
              "lines.schema.json", "id")

print(f"\n[contracts] 通过 {ok} / 失败 {fail}")
sys.exit(0 if fail == 0 else 1)
