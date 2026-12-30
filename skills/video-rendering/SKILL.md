---
name: video-rendering
description: 当 07_mix.wav 已就绪、需要出片时使用：按目标规格裁切或缩放画面、两遍 loudnorm 后封装为 1080×1920 的 mp4。
---

# 视频封装（S8）

把新音轨合回画面，输出竖屏成片。

## 输入

源视频、`work/07_mix.wav`、`work/01_probe.json`（决定裁切还是缩放）。

## 产出

`output/final_1080x1920.mp4`：x264、`crf` 与 `preset` 取自 `config.ENCODE`，音频 aac，两遍 loudnorm。

## 拒绝什么

- 源片规格既不是 1440×1920 也不是目标尺寸：按等比放大后中心裁切，不拉伸变形
- ffmpeg 非零退出：抛出，不留下半成品当成片（S9 的 G01 也会拦住零字节文件）

## 跑法

```bash
PYTHONPATH=. python skills/video-rendering/render.py source.mp4
```
