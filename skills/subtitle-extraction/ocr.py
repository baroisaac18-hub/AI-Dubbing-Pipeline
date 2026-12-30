"""s2_ocr.py — 硬字幕抽取。

按 OCR.fps 抽帧 → 裁字幕带 → tesseract 识别 → 时间轴合并去抖。
产出 02_ocr.json：[{start, end, text, score}, ...]

识别语言来自 config.LANG['source']（显式覆盖键 config.OCR['lang']），默认 zh →
chi_sim。语言包没装时在抽帧前就报错：tesseract 缺包不抛错、只返回空文本，
不拦下来就会一路跑出"没有台词"的成片。

词块拼接也按语言区分：空格分词的语言（en / ar / …）用空格连，中日泰一类直接相连。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import config as C
from pipeline.runtime import languages as L


def extract_frames(src: str, tmpdir: Path) -> list[tuple[float, Path]]:
    """抽帧并裁到字幕带。返回 [(t_sec, png_path), ...]"""
    fps = C.OCR["fps"]
    w = C.VIDEO["target_w"]
    pattern = tmpdir / "f_%06d.png"
    vf = (
        f"fps={fps},"
        f"crop={w}:{C.OCR['y1'] - C.OCR['y0']}:0:{C.OCR['y0']}"
    )
    cmd = [C.ffmpeg_bin(), "-v", "error", "-i", src,
           "-vf", vf, "-q:v", "2", str(pattern)]
    subprocess.run(cmd, check=True)
    frames = sorted(tmpdir.glob("f_*.png"))
    return [(i / fps, p) for i, p in enumerate(frames)]


def join_words(words: list[str], lang: str) -> str:
    """把 tesseract 的词块拼成一行。

    空格分词的语言（en / ar / …）必须保留词间空格；中日泰一类如果也插空格，
    一句话会被拆成一堆孤立词块。lang 是源语言，不是 tesseract 包名。
    """
    joiner = L.token_joiner(lang)
    if joiner:
        return re.sub(r"\s+", " ", joiner.join(words)).strip()
    return re.sub(r"\s+", "", "".join(words))


def ocr_one(img: Path, lang: str | None = None) -> tuple[str, float]:
    """返回 (清洗后文本, 平均置信度)。无 tesseract 时明确报错，不静默返回空。"""
    try:
        import pytesseract
        from PIL import Image
    except ImportError as e:
        raise RuntimeError("需要 pytesseract 与 Pillow：pip install pytesseract pillow") from e

    lang = lang or L.resolve_ocr_lang(C.LANG["source"], C.OCR["lang"])
    cfg = f"--psm {C.OCR['psm']} -l {lang}"
    data = pytesseract.image_to_data(
        Image.open(img), config=cfg, output_type=pytesseract.Output.DICT
    )
    words, scores = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        t = (txt or "").strip()
        if not t:
            continue
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if c < 0:
            continue
        words.append(t)
        scores.append(c / 100.0)
    text = join_words(words, C.LANG["source"])
    score = sum(scores) / len(scores) if scores else 0.0
    return text, score


def merge_timeline(raw: list[dict]) -> list[dict]:
    """相邻帧同文本合并；丢弃过短或重复条目。"""
    gap = C.OCR["merge_gap_sec"]
    min_dur = C.OCR["min_dur_sec"]
    out: list[dict] = []
    for item in raw:
        if not item["text"]:
            continue
        if out and item["text"] == out[-1]["text"] and item["start"] - out[-1]["end"] <= gap:
            out[-1]["end"] = item["end"]
            out[-1]["score"] = max(out[-1]["score"], item["score"])
            continue
        # 滑窗去重：同文本在 1.5s 内再次出现视为抖动
        if any(p["text"] == item["text"] and item["start"] - p["end"] < 1.5 for p in out[-4:]):
            continue
        out.append(dict(item))
    return [o for o in out if (o["end"] - o["start"]) >= min_dur]


def resolve_lang_or_explain() -> str | None:
    """确定 OCR 语言包并在抽帧前核对是否安装。失败返回 None（已打印原因）。"""
    try:
        lang = L.resolve_ocr_lang(C.LANG["source"], C.OCR["lang"])
    except L.LanguageConfigError as e:
        print(f"[s2] 语言配置有问题，停止：\n{e}", file=sys.stderr)
        return None
    try:
        import pytesseract
        installed = pytesseract.get_languages(config="")
    except ImportError:
        print("需要 pytesseract 与 Pillow：pip install pytesseract pillow", file=sys.stderr)
        return None
    except Exception as e:  # noqa: BLE001  tesseract 二进制不在 PATH 等
        print(f"[s2] 查不到 tesseract 的语言包列表：{str(e)[:200]}", file=sys.stderr)
        return None
    try:
        L.check_lang_pack(lang, installed)
    except L.LanguagePackError as e:
        print(f"[s2] {e}", file=sys.stderr)
        return None
    return lang


def main(src: str) -> int:
    lang = resolve_lang_or_explain()
    if lang is None:
        return 2
    print(f"[s2] OCR 语言包 {lang}（源语言 {L.norm_code(C.LANG['source'])}，"
          f"{L.target_direction(C.LANG['source'])}）")
    with tempfile.TemporaryDirectory(dir=C.WORK) as td:
        tmpdir = Path(td)
        frames = extract_frames(src, tmpdir)
        print(f"[s2] 抽帧 {len(frames)} 张 @ {C.OCR['fps']}fps")
        step = max(1, int(C.OCR["fps"]))  # 每帧都识别，步长仅用于日志节流
        raw, last_text = [], None
        for i, (t, p) in enumerate(frames):
            text, score = ocr_one(p, lang)
            if score < C.OCR["min_score"]:
                text = ""
            raw.append({"start": t, "end": t + 1.0 / C.OCR["fps"],
                        "text": text, "score": round(score, 3)})
            if text and text != last_text:
                print(f"[s2]  {t:7.2f}s  {score:.2f}  {text}")
                last_text = text
            elif i % 60 == 0:
                print(f"[s2]  ... {t:.1f}s / {frames[-1][0]:.1f}s")

    merged = merge_timeline(raw)
    C.F_OCR.write_text(json.dumps(merged, ensure_ascii=False, indent=2))
    print(f"[s2] 合并后 {len(merged)} 条字幕 → {C.F_OCR.name}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python s2_ocr.py <source.mp4>", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(main(sys.argv[1]))