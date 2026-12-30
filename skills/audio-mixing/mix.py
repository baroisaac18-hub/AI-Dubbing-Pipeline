"""s7_mix.py — 对白与伴奏混音。

流程：
  1. 按 04_lines.json 时间窗把每句 TTS 放到 44.1k 静音轨上（超窗句按 max_tempo 压缩）
  2. 人声轨做 Haas 展宽（左右 12ms 差 + 0.18 增益）
  3. 伴奏轨按 bg_base 调平，人声段用侧链压 duck_depth
  4. 合成 → 44.1k 立体声 07_mix.wav

不做任何"听感美化"以外的处理；所有常量来自 config.MIX。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import config as C


def read_f32(path: Path, sr: int) -> "np.ndarray":
    import numpy as np
    raw = subprocess.run(
        [C.ffmpeg_bin(), "-v", "error", "-i", str(path),
         "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def load_mono(path: Path, sr: int) -> "np.ndarray":
    import numpy as np
    raw = subprocess.run(
        [C.ffmpeg_bin(), "-v", "error", "-i", str(path),
         "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def tempo_stretch(x: "np.ndarray", factor: float) -> "np.ndarray":
    """线性插值时间压缩。factor>1 表示需要变快。"""
    if abs(factor - 1.0) < 0.01:
        return x
    n_out = int(len(x) / factor)
    idx = (__import__("numpy").linspace(0, len(x) - 1, n_out)).astype("int64")
    return x[idx]


def main() -> int:
    import numpy as np

    sr = C.MIX["sample_rate"]
    lines = json.loads(C.F_LINES.read_text())
    inst_p = C.F_STEM / "inst.wav"
    if not inst_p.exists():
        print("缺少 06_stems/inst.wav，请先运行 s6_separate.py", file=sys.stderr)
        return 2

    bg = read_f32(inst_p, sr)
    total = len(bg)
    voice = np.zeros(total, dtype=np.float32)
    placed, missing = 0, []

    for l in lines:
        if not l.get("ready"):
            continue
        wav = C.F_TTS_DIR / f"{l['id']}.wav"
        if not wav.exists():
            missing.append(l["id"])
            continue
        clip = load_mono(wav, sr)
        slot = int(l["dur"] * sr)
        if len(clip) > slot and slot > 0:
            clip = tempo_stretch(clip, len(clip) / slot)
        start = int(l["start"] * sr)
        end = min(start + len(clip), total)
        if start >= total:
            continue
        voice[start:end] += clip[:end - start]
        placed += 1

    if placed == 0:
        print("没有人声被放置，检查 04_lines/05_tts", file=sys.stderr)
        return 2
    if missing:
        print(f"[s7] 警告：{len(missing)} 句缺少 TTS 文件", file=sys.stderr)

    # --- 人声增益 + Haas 展宽
    g = 10 ** (C.MIX["voice_gain_db"] / 20)
    d = int(C.MIX["haas_delay_ms"] * sr / 1000)
    hg = C.MIX["haas_gain"]
    vL = voice * g
    vR = voice * g
    vL[d:] += hg * voice[:-d]
    vR[:total - d] += hg * voice[d:]
    voice_st = np.stack([vL, vR], axis=1)

    # --- 伴奏调平
    bg = bg * (10 ** (C.MIX["bg_base_db"] / 20))

    # --- 侧链：人声包络压低伴奏
    env = np.abs(voice)
    win = int(0.05 * sr)
    kern = np.ones(win, dtype=np.float32) / win
    env = np.convolve(env, kern, mode="same")
    thr = np.percentile(env, 80) if env.max() > 0 else 0
    duck = np.ones(total, dtype=np.float32)
    mask = env > max(thr, 1e-4)
    depth = 10 ** (C.MIX["duck_depth_db"] / 20)
    duck[mask] = depth
    # 平滑 attack/release
    a = np.exp(-1.0 / max(1, C.MIX["duck_attack_ms"] * sr / 1000))
    r = np.exp(-1.0 / max(1, C.MIX["duck_release_ms"] * sr / 1000))
    sm = np.empty_like(duck)
    cur = 1.0
    for i in range(total):
        target = duck[i]
        coef = a if target < cur else r
        cur = coef * cur + (1 - coef) * target
        sm[i] = cur
    bg_st = bg * sm[:, None]

    mix = np.clip(voice_st + bg_st, -1.0, 1.0)
    inter = (mix * 32767).astype("int16").tobytes()
    subprocess.run(
        [C.ffmpeg_bin(), "-y", "-v", "error", "-f", "s16le",
         "-ar", str(sr), "-ac", "2", "-i", "-", str(C.F_MIX)],
        input=inter, check=True,
    )

    rms = float(np.sqrt((mix ** 2).mean()))
    peak = float(np.abs(mix).max())
    print(f"[s7] 放置 {placed} 句 | 混音 {total/sr:.2f}s | RMS={rms:.4f} 峰值={peak:.3f}")
    print(f"[s7] → {C.F_MIX}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())