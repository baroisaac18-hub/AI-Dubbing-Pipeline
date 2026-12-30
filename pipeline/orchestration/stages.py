"""stages.py — 阶段注册表（唯一事实来源）。

新增阶段只在这里登记；orchestrator 与文档都从注册表读取，避免三处不同步。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Stage:
    key: str
    skill: str              # 对应 skills/ 下的目录名
    module: str             # skills/<skill>/<module>.py
    title: str
    needs_src: bool = False
    produces: str = ""      # 关键产物（相对仓库根）
    blocks_on_fail: bool = True


STAGES: tuple[Stage, ...] = (
    Stage("s1", "source-validation", "probe.py", "源片核对",
          needs_src=True, produces="work/01_probe.json"),
    Stage("s2", "subtitle-extraction", "ocr.py", "硬字幕抽取",
          needs_src=True, produces="work/02_ocr.json"),
    Stage("s3", "subtitle-processing", "cards.py", "字幕卡构建",
          produces="work/03_cards.json"),
    Stage("s4", "arabic-localization", "localize.py", "断句与译语回填",
          produces="work/04_lines.json"),
    Stage("s5", "tts-generation", "tts.py", "目标语 TTS",
          produces="work/05_tts/index.json"),
    Stage("s6", "audio-separation", "mdx.py", "伴奏分离",
          needs_src=True, produces="work/06_stems/inst.wav"),
    Stage("s7", "audio-mixing", "mix.py", "混音",
          produces="work/07_mix.wav"),
    Stage("s8", "video-rendering", "render.py", "封装",
          needs_src=True, produces="output/final_1080x1920.mp4"),
    Stage("s9", "quality-control", "gates.py", "质检闸门",
          produces="output/qc_report.json"),
)

BY_KEY: dict[str, Stage] = {s.key: s for s in STAGES}
KEYS: list[str] = [s.key for s in STAGES]


def get(key: str) -> Stage:
    if key not in BY_KEY:
        raise KeyError(f"未知阶段 {key}，可用: {', '.join(KEYS)}")
    return BY_KEY[key]