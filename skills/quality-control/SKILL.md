---
name: quality-control
description: 当成片已产出、需要在交付前做最后判定时使用：跑 12 项闸门，任何一项不通过即不出片，并写出带源片指纹的 qc_report.json。
---

# 质检闸门（S9）

交付前的最后一道门。12 项闸门全过才算出片，任何一项不过即整体 FAIL。

## 输入

`output/final_1080x1920.mp4` 加中间产物：`01_probe.json`、`04_lines.json`、`05_tts/index.json`、`06_stems/stats.json`、`07_mix.wav`。

## 产出

`output/qc_report.json`：`{identity, overall, gates[]}`。

`identity` 记录这次判定评的是什么：源片 `source_sha256`、`config.py` 的哈希、UTC 时间戳、python / ffmpeg / tesseract / onnxruntime 版本。没有这份指纹，报告只是一段日志，无法证明它评的是当前这条成片。

`identity` 里另有两块记录，回答"这次是怎么跑的"（只记录，不参与判定）：

- `languages`：语言对、书写方向、OCR 语言包、TTS 音色、长度比边界及其依据（`measured` / `heuristic`）、译文来源统计
- `runtime`：S6 实际用的 onnxruntime provider、是否回退、请求的与实际的是否一致

语言或设备配置不合法时这两块会写 `unresolved: …` 而不是让质检崩掉。

## 拒绝什么

三种结局，互不替代：

- `0` PASS：12 项全过
- `1` FAIL：至少一项不过，列出是哪几项
- `3` BLOCKED：输入缺失（没有源片指纹、没有 TTS 索引、没有台词），**不判 PASS 也不判 FAIL**，因为"判断不了"不等于"没问题"

## 跑法

```bash
PYTHONPATH=. python skills/quality-control/gates.py
```
