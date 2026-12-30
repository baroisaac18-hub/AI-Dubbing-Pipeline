---
name: source-validation
description: 当需要确认源片能否进入配音流水线时使用：读取时长、分辨率、帧率与音轨规格，判定是否符合 1080×1920 竖屏目标，只写 01_probe.json，不改动媒体。
---

# 源片核对（S1）

流水线的第一道门。只读源片，判断它值不值得往下走，并把后续阶段需要的参数落盘。

## 输入

一个源视频路径。用 ffprobe 读容器与流信息，不解码、不改动文件。

## 产出

`work/01_probe.json`：

- `src` 源片路径，`source_sha256` 与 `source_size_bytes` 源片指纹
- `duration` 秒
- `video` 宽、高、帧率、编码、像素格式
- `audio` 采样率与声道；无音轨时为 `null`
- `is_target_size` 是否已经是 1080×1920

`source_sha256` 是下游质检报告用来绑定"这份报告评的是哪条源片"的依据，删掉它 S9 会拒绝出结论。

## 拒绝什么

- 源片不存在或 ffprobe 读不了：报错退出，不产出半份 JSON
- 没有视频流：退出码 2，不猜规格
- 没有音轨：继续，但在 stderr 明确警告 S6 将无输入

## 跑法

```bash
PYTHONPATH=. python skills/source-validation/probe.py source.mp4
```
