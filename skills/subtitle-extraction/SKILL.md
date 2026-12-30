---
name: subtitle-extraction
description: 当源片带硬字幕、需要先得到时间轴文本时使用：按固定帧率抽帧、裁出字幕带、用 tesseract 按源语言识别并合并去抖，产出 02_ocr.json；语言包或识别依赖缺失时报错而不是返回空。
---

# 硬字幕抽取（S2）

把烧在画面上的中文字幕变成带时间的文本。这是全流程唯一依赖 OCR 的阶段，也是误差来源最大的一步。

## 输入

源视频。按 `config.OCR` 的帧率抽帧，裁到字幕带 `y0..y1`，逐帧送 tesseract。

识别语言由 `config.LANG["source"]` 决定（`config.OCR["lang"]` 可显式覆盖）：`zh` →
`chi_sim`、`ar` → `ara`、`en` → `eng`…… 映射表在 `pipeline/runtime/languages.py`。

## 产出

`work/02_ocr.json`：`[{start, end, text, score}]`。相邻同文本合并，1.5 秒内重复出现视为抖动丢弃，短于 `min_dur_sec` 的条目丢弃。

## 拒绝什么

- **语言包没装**：抽帧之前就停下，报错里给 `apt install tesseract-ocr-xxx`。tesseract
  缺包不抛错、只返回空文本，不提前拦就会跑出"没有台词"的成品
- 未收录的源语言：报错并指向 `config.OCR["lang"]`，不猜包名
- 缺 pytesseract 或 Pillow：抛错并说明装什么，**不静默返回空列表**
- 置信度低于 `min_score` 的帧：文本置空，不把噪声写进契约
- 抽帧失败：ffmpeg 非零退出直接抛出

## 词块怎么拼

空格分词的语言（`en` / `ar` / …）用空格拼，中日泰一类直接相连——给中文插空格会把
一句话拆成孤立词块，给英文去掉空格会把整句粘成一串。判据同样来自源语言。

## 已知弱点

时间轴来自画面文字的 OCR，不来自音轨。语音起点与字幕起点天然有几十毫秒到几百毫秒的差，这条误差会一路传到 S8。用 VAD 对齐人声是计划中的改进，尚未实现。

## 跑法

```bash
PYTHONPATH=. python skills/subtitle-extraction/ocr.py source.mp4
```
