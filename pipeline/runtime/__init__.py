"""pipeline/runtime — 跨阶段的运行时决策。

两个模块：
  languages.py  语言对（源语言 → 目标语言）→ OCR 语言包 / TTS 音色 / 长度比边界
  providers.py  onnxruntime 执行提供者（GPU 优先，CPU 兜底）的选择与记录

放在 pipeline/ 而不是某个 skill 里，是因为这些决策被多个阶段共用，而且 S9 的
质检报告要能写出"这次到底用的是什么语言对、什么推理设备"。
"""
