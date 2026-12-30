"""s3_cards.py — 字幕卡构建。

把 OCR 时间轴整理成"卡片"：一张卡 = 一次屏幕显示，带稳定 ID（C001…）。
单卡超长时按 max_card_sec 切分，卡间插入 pad。
产出 03_cards.json：{cards:[{id,start,end,dur,text}], stats:{...}}
"""
from __future__ import annotations

import json
import sys

import config as C


def split_long(card: dict, max_sec: float) -> list[dict]:
    dur = card["end"] - card["start"]
    if dur <= max_sec:
        return [card]
    n = int(dur // max_sec) + 1
    step = dur / n
    parts, text = [], card["text"]
    # 文本按长度均分，避免一张卡里塞整段
    per = max(1, len(text) // n)
    for i in range(n):
        seg = text[i * per:(i + 1) * per] if i < n - 1 else text[i * per:]
        parts.append({
            "start": round(card["start"] + i * step, 3),
            "end": round(card["start"] + (i + 1) * step, 3),
            "text": seg or text,
        })
    return parts


def main() -> int:
    if not C.F_OCR.exists():
        print("缺少 02_ocr.json，请先运行 s2_ocr.py", file=sys.stderr)
        return 2
    items = json.loads(C.F_OCR.read_text())

    pad = C.CARDS["pad_sec"]
    cards: list[dict] = []
    for it in items:
        base = {
            "start": max(0.0, it["start"] - pad),
            "end": it["end"] + pad,
            "text": it["text"],
        }
        cards.extend(split_long(base, C.CARDS["max_card_sec"]))

    for i, c in enumerate(cards, 1):
        c["id"] = f"C{i:03d}"
        c["dur"] = round(c["end"] - c["start"], 3)
    cards.sort(key=lambda c: c["start"])

    stats = {
        "count": len(cards),
        "total_text_chars": sum(len(c["text"]) for c in cards),
        "total_speech_sec": round(sum(c["dur"] for c in cards), 2),
        "avg_dur": round(sum(c["dur"] for c in cards) / len(cards), 3) if cards else 0.0,
    }
    C.F_CARDS.write_text(
        json.dumps({"cards": cards, "stats": stats}, ensure_ascii=False, indent=2)
    )
    print(f"[s3] {stats['count']} 张卡 / {stats['total_text_chars']} 字 / "
          f"台词总长 {stats['total_speech_sec']}s → {C.F_CARDS.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())