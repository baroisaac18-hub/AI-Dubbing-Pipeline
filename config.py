"""
config.py — 全部可调参数集中在此，脚本不含硬编码常量。

设计原则：
  1. 任何阶段只从本文件取值，不在业务代码里写死数字。
  2. 路径全部可通过环境变量覆盖，便于 CI 与本地复用。
  3. 数值常量旁标注其来源（实测 / 上游默认 / 经验值）。
  4. 语言相关的东西（OCR 语言包、TTS 音色、长度比边界）不写死：由 LANG 的
     语言对推导，见 pipeline/runtime/languages.py。默认 zh → ar 保持原行为。
"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------- 路径
ROOT = Path(os.environ.get("DUB_ROOT", Path(__file__).resolve().parent))
WORK = Path(os.environ.get("DUB_WORK", ROOT / "work"))
OUT = Path(os.environ.get("DUB_OUT", ROOT / "output"))
MODELS = Path(os.environ.get("DUB_MODELS", ROOT / "models"))
SKILLS = Path(os.environ.get("DUB_SKILLS", ROOT / "skills"))

for _d in (WORK, OUT, MODELS, SKILLS):
    _d.mkdir(parents=True, exist_ok=True)

# 中间产物（每阶段一个 JSON / TSV，便于断点续跑与人工核查）
F_PROBE = WORK / "01_probe.json"
F_OCR = WORK / "02_ocr.json"
F_CARDS = WORK / "03_cards.json"
F_LINES = WORK / "04_lines.json"
F_TTS_DIR = WORK / "05_tts"
F_STEM = WORK / "06_stems"
F_MIX = WORK / "07_mix.wav"
F_FINAL = OUT / "final_1080x1920.mp4"
F_QC = OUT / "qc_report.json"

# ---------------------------------------------------------------- 语言对
# 源语言 → 目标语言。改这一处，S2 的 OCR 语言包、S4 的长度比边界、S5 的音色
# 一起跟着换。默认 zh → ar，与改造前完全一致。
# 下面三个阶段各自还有一个显式覆盖键（OCR['lang'] / TTS['voice'] /
# LINES['ratio_min'+'ratio_max']），填了就优先于本表，用于表里没收录的语言。
LANG = {
    "source": "zh",      # 源片字幕语言（BCP-47 主子标签）
    "target": "ar",      # 译文与配音语言
}

# ---------------------------------------------------------------- 源片
VIDEO = {
    # 竖屏目标规格
    "target_w": 1080,
    "target_h": 1920,
    # 源片 1440x1920 → 中心裁切到 1080x1920：x 偏移 = (1440-1080)//2
    "crop": "1080:1920:180:0",
    "fps": 30,
    # 若源片已是目标尺寸，设 None 跳过裁切
    "scale_if_needed": True,
}

# ---------------------------------------------------------------- S2 OCR
OCR = {
    "fps": 2.0,               # 抽帧频率；2fps 足够覆盖口语字幕
    "y0": 1000,               # 字幕带纵向范围（像素）
    "y1": 1600,
    "min_score": 0.45,        # tesseract 置信度下限
    # None = 按 LANG['source'] 查表（zh → chi_sim）；直接写包名即覆盖，
    # 多语言混排可用 'eng+chi_sim'。缺包会在抽帧前报错，不会返回空结果。
    "lang": None,
    "psm": 7,                 # 单行文本
    # 同一条字幕在相邻帧重复出现 → 合并为一条（去抖）
    "merge_gap_sec": 0.6,
    "min_dur_sec": 0.35,
}

# ---------------------------------------------------------------- S3 字幕卡
CARDS = {
    # 单卡最长停留，超过则强制切分，避免长句堆积
    "max_card_sec": 6.0,
    "pad_sec": 0.05,
}

# ---------------------------------------------------------------- S4 断句 / 回填
LINES = {
    "max_chars": 42,          # 单句中文上限
    "min_chars": 2,
    # 译语/源语长度比合理区间（字符数，含空格）；超出视为译文异常。
    # None = 按 LANG['target'] 查表：ar 是 1.0~3.2（历史实测），其他语言见
    # pipeline/runtime/languages.py 的 RATIO_BOUNDS。表里没有的语言必须在这里
    # 成对写死——给一个错的边界等于让闸门失效。
    "ratio_min": None,
    "ratio_max": None,
    # 判为"需要配音"的最小源文字符数（键名带 _zh 是历史遗留，对其他源语言同样适用）
    "dubtable_min_zh": 4,
    # 固定文本黑名单（免责声明、备案号等）——命中即标记不可配音
    "skip_patterns": [
        r"剧情纯属虚构",
        r"树立正确",
        r"网微剧备字",
        r"如有雷同",
    ],
    "trans_file": WORK / "04_trans.tsv",
    "trans_supp_file": WORK / "04_trans_supp.tsv",
    # 译文来源。默认 supplied：只认人给的译稿，缺译即阻塞（fail-closed）。
    # mode = "model" 时允许模型补译，但必须先配置 key；没 key 就报错，
    # 绝不会拿原文冒充译文。用了哪一路会逐句记进 04_lines.json 的 trans_source。
    "translation": {
        "mode": "supplied",          # supplied | model
        "model": "gpt-4o-mini",      # 兼容 OpenAI /chat/completions 的模型名
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "DUB_TRANSLATE_API_KEY",   # 从环境变量读，不落盘
        "timeout_sec": 60,
        "batch_size": 20,             # 每次请求送多少句
    },
}

# ---------------------------------------------------------------- S5 TTS
TTS = {
    # None = 按 LANG['target'] 查表（ar → ar-SA-HamedNeural）；写死音色名即覆盖。
    "voice": None,
    "rate": "+0%",
    "volume": "+0%",
    # edge-tts 原生约 -22 LUFS / 首尾静音 0.16~0.7s，必须先裁静音再归一
    "silence_thresh_db": -45,
    "silence_keep_sec": 0.03,
    "loudnorm": "I=-17:TP=-1.5:LRA=11",
    "sample_rate": 24000,
    "max_tempo": 1.40,        # 超限句数要压到个位数，否则对白赶
}

# ---------------------------------------------------------------- S6 音轨分离
SEPARATE = {
    "model": "UVR-MDX-NET-Inst_HQ_3.onnx",
    # onnxruntime 执行提供者。[] = 自动：CUDA → DirectML → CoreML → CPU，
    # 取第一个可用的加速器，末尾挂 CPU 兜底；没有 GPU 就是纯 CPU，行为不变。
    # 显式写了名字就按写的来，写了但装不上会报错（不静默降级）。
    # 例：["CUDAExecutionProvider"]、["cpu"]、["dml"]。
    "providers": [],
    "n_fft": 7680,            # 由 ONNX 输入维度反推，不可随意改
    "hop": 1024,
    "dim_f": 3072,
    "dim_t": 256,
    "chunk_sec": 12.0,
    "overlap_sec": 1.0,
}

# ---------------------------------------------------------------- S7 混音
MIX = {
    "voice_gain_db": 0.0,
    "bg_base_db": -3.0,       # 伴奏基准电平（相对人声）
    "duck_depth_db": -9.0,    # 人声段侧链压低量
    "duck_attack_ms": 40,
    "duck_release_ms": 260,
    "haas_gain": 0.18,        # 立体声展宽
    "haas_delay_ms": 12,
    "sample_rate": 48000,
}

# ---------------------------------------------------------------- S8 封装
ENCODE = {
    "vcodec": "libx264",
    "crf": 21,
    "preset": "medium",
    "pix_fmt": "yuv420p",
    "acodec": "aac",
    "abitrate": "192k",
    "loudnorm": "I=-14:TP=-1.5:LRA=11",   # 平台投放标准
}

# ---------------------------------------------------------------- S9 QC 闸门
QC = {
    "min_duration_sec": 1.0,
    "max_av_drift_ms": 120.0,      # 音画偏移上限
    "min_voice_rms": 0.02,
    "max_voice_peak": 0.98,
    "min_coverage": 0.95,          # 有台词的句子中被配音覆盖的比例
    "max_ratio_violation": 0.05,   # 译文长度比异常句占比上限
    "require_silence_tail_sec": 0.2,
}

# ---------------------------------------------------------------- ffmpeg 解析顺序
def ffmpeg_bin() -> str:
    """env → skills/bin → 系统 PATH，找不到就抛错（不要静默降级）。"""
    import shutil

    cand = os.environ.get("DUB_FFMPEG")
    if cand and Path(cand).exists():
        return cand
    local = SKILLS / "bin" / "ffmpeg"
    if local.exists():
        return str(local)
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    raise RuntimeError(
        "ffmpeg 未找到：设置 DUB_FFMPEG，或把二进制放到 skills/bin/ffmpeg"
    )