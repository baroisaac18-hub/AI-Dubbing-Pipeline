---
name: audio-separation
description: 当需要从源片取出伴奏轨、去掉原人声时使用：用 UVR-MDX-NET ONNX 模型分离（有 GPU 用 GPU，没有就 CPU），产出 06_stems/inst.wav、人声占比统计与实际使用的推理设备。
---

# 伴奏分离（S6）

从源片音轨里分出伴奏与人声。原人声必须去掉，否则会和阿语配音叠在一起。

## 输入

源视频。模型权重不入库，需自行下载 `UVR-MDX-NET-Inst_HQ_3.onnx` 放进 `models/`。

## 产出

`work/06_stems/inst.wav` 伴奏轨，加 `work/06_stems/stats.json`（含 `voc_ratio` 人声占比
与 `provider` 推理设备记录）。`voc_ratio` 落在 0.15~0.85 之外说明分离没起作用，S9 的
G11 会拦住。

`provider` 里记的是**实际**用上的 provider（以 `InferenceSession.get_providers()`
为准），不是"请求了什么"。请求 CUDA 但系统缺运行库时 onnxruntime 会退回 CPU，这时
`fell_back: true`、`provider_used: CPUExecutionProvider`。S9 把它抄进质检报告的
`identity.runtime`，所以一份报告能说清是 GPU 还是 CPU 跑出来的。

## 推理设备怎么选

`config.SEPARATE["providers"]` 为空 = 自动：CUDA → DirectML → CoreML → CPU，取第一个
可用的加速器，CPU 兜底；一个都没有就是纯 CPU，行为与改造前一致。显式写了名字却装不上
会抛错，不静默降级。

## 拒绝什么

- 缺模型或 onnxruntime：报错并写明从哪里下载、放到哪个路径，不静默退化成"直接混原音"
- 显式指定的 provider 不可用：报错并列出当前可用的 provider，不偷偷跑 CPU
- 源片无音轨：报错退出

## 跑法

```bash
PYTHONPATH=. python skills/audio-separation/mdx.py source.mp4
```
