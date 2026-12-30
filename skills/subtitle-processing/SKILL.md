---
name: subtitle-processing
description: 当已有 02_ocr.json、需要把识别时间轴整理成可配音的卡片时使用：补齐前后留白、切分过长卡、分配 C001 起的稳定 ID，产出 03_cards.json。
---

# 字幕卡构建（S3）

把 OCR 的原始时间轴整理成"一张卡 = 一次屏幕显示"，并给每张卡一个稳定 ID。ID 是后续译文表、配音文件、质检报告共用的主键，改不得。

## 输入

`work/02_ocr.json`。

## 产出

`work/03_cards.json`：`{cards: [{id, start, end, dur, text}], stats: {count, total_text_chars, total_speech_sec, avg_dur}}`。卡片前后各留 `pad_sec`，超过 `max_card_sec` 的卡按时间均分切开，文本按长度切分。

## 拒绝什么

- 缺 `02_ocr.json`：退出码 2，并说明先跑哪一步
- 卡片 ID 必须匹配 `^C[0-9]{3,}$`，由 schema 兜底

## 跑法

```bash
PYTHONPATH=. python skills/subtitle-processing/cards.py
```
