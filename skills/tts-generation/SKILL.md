---
name: tts-generation
description: 当 04_lines.json 已就绪、需要为每句译文生成配音时使用：按目标语言选 edge-tts 音色，合成后裁掉首尾静音并做响度归一，逐句落盘并记录 tempo 超限。
---

# 目标语语音合成（S5）

逐句合成配音，并把每句的实际时长与时间窗对齐情况记下来，交给 S7 决定要不要压缩。

## 音色从哪来

`config.TTS["voice"]` 显式指定优先；为空时按 `config.LANG["target"]` 查
`pipeline/runtime/languages.py` 的 `EDGE_VOICES`（`ar` → `ar-SA-HamedNeural`、
`en` → `en-US-GuyNeural` …）。表里没有的语言**报错**，不猜——猜错音色会合成出
另一种语言的声音。音色名格式不对也会在合成前拦下。

合成前会删掉文本里的双向控制符（U+200E/200F/202A-202E/2066-2069）：这些字符
看不见，却会让 TTS 多出停顿、让长度比多算字符。

## 输入

`work/04_lines.json`，只取 `ready` 为真的句子。

## 产出

`work/05_tts/<line_id>.wav` 每句一个，加 `work/05_tts/index.json`：每句的 `ok / file / tts_dur / slot_dur / tempo / over_tempo`。

合成后强制两步处理，两步都来自实测踩坑：先 `silenceremove` 裁掉首尾静音（edge-tts 句首约 0.16 秒、句尾约 0.7 秒静音），再 `loudnorm` 归一到 `I=-17 TP=-1.5`。

## 拒绝什么

- 缺 `04_lines.json`：退出码 2
- 缺 edge-tts：抛错说明装什么
- 目标语言没有音色映射、或音色名不合格式：退出码 2，说明该在 `config.TTS["voice"]` 写什么
- 任一句合成失败：**该句记为 `ok: false` 并继续**，整批结束后退出码 1，不把失败句当成功句

`index.json` 为空或缺句时，S9 的 G09 会判 BLOCKED，不会因为"没有失败"而放行。

## 跑法

```bash
PYTHONPATH=. python skills/tts-generation/tts.py
```
