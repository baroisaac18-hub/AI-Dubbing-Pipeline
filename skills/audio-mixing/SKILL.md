---
name: audio-mixing
description: 当配音与伴奏都就绪、需要合成一条对白轨时使用：按时间窗铺放每句配音、伴奏侧链避让、人声适度展宽，产出 07_mix.wav。
---

# 混音（S7）

把逐句配音按时间窗铺到一条轨上，再和伴奏合成。

## 输入

`work/04_lines.json`（时间窗）、`work/05_tts/*.wav`（配音）、`work/06_stems/inst.wav`（伴奏）。

## 产出

`work/07_mix.wav`，44.1k 立体声。

流程：按时间窗放句，超窗句按 `max_tempo` 压缩 → 人声做 Haas 展宽（左右 12ms、0.18 增益）→ 伴奏按 `bg_base` 调平，人声段侧链压 `duck_depth`。

## 拒绝什么

- 缺 `06_stems/inst.wav`：退出码 2
- 缺某句配音：报错，不用静音顶替（静音会让 G07 覆盖率看起来正常而实际没配）

## 跑法

```bash
PYTHONPATH=. python skills/audio-mixing/mix.py
```
