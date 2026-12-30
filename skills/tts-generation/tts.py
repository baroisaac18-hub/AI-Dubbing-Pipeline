"""s5_tts.py — 目标语语音合成（默认阿拉伯语，音色随语言对切换）。

要点（踩坑沉淀）：
  edge-tts 原生响度约 -22 LUFS，且句首尾自带 0.16~0.7s 静音；直接用会让
  人声被 BGM 压住，并导致时间轴 drift。因此每句落盘后强制两步：
    1. silenceremove 裁首尾静音（-45dB / 留 30ms）
    2. loudnorm 统一到 I=-17 TP=-1.5
  再按句时长与原时间窗比对，超过 max_tempo 时记录（不自动拉伸，交由 S7 处理）。

音色来源：config.TTS['voice'] 显式覆盖，否则按 LANG['target'] 查
pipeline/runtime/languages.py 的 EDGE_VOICES 表。表里没有的语言直接报错，
不猜一个"差不多"的音色——那会合成出另一种语言的声音。

输出：work/05_tts/<line_id>.wav + 05_tts/index.json
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import config as C
from pipeline.runtime import languages as L


def wav_dur(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def postprocess(raw: Path, dst: Path) -> None:
    """裁静音 → 响度归一，两步一条命令链完成。"""
    th = C.TTS["silence_thresh_db"]
    keep = C.TTS["silence_keep_sec"]
    af = (
        f"silenceremove=start_periods=1:start_silence=0:start_threshold={th}dB,"
        f"areverse,"
        f"silenceremove=start_periods=1:start_silence=0:start_threshold={th}dB,"
        f"areverse,"
        f"loudnorm={C.TTS['loudnorm']}"
    )
    cmd = [C.ffmpeg_bin(), "-y", "-v", "error", "-i", str(raw),
           "-af", af, "-ar", str(C.TTS["sample_rate"]), "-ac", "1", str(dst)]
    subprocess.run(cmd, check=True)


async def synth(text: str, raw: Path, voice: str) -> None:
    try:
        import edge_tts
    except ImportError as e:
        raise RuntimeError("需要 edge-tts：pip install edge-tts") from e
    comm = edge_tts.Communicate(
        text, voice, rate=C.TTS["rate"], volume=C.TTS["volume"]
    )
    await comm.save(str(raw))


async def run(lines: list[dict], voice: str) -> list[dict]:
    C.F_TTS_DIR.mkdir(parents=True, exist_ok=True)
    index = []
    targets = [l for l in lines if l["ready"]]
    print(f"[s5] 需合成 {len(targets)} 句 / 语音 {voice}")
    for i, l in enumerate(targets, 1):
        raw = C.F_TTS_DIR / f"{l['id']}.raw.mp3"
        dst = C.F_TTS_DIR / f"{l['id']}.wav"
        # 去掉双向控制符再送合成：看不见的控制符会让 TTS 多出停顿
        text = L.normalize_target_text(l["ar"])
        try:
            await synth(text, raw, voice)
            postprocess(raw, dst)
            raw.unlink(missing_ok=True)
            dur = wav_dur(dst)
        except Exception as e:  # 单句失败不中断整批，但必须记录
            print(f"[s5] {l['id']} 失败: {e}", file=sys.stderr)
            index.append({"id": l["id"], "ok": False, "err": str(e)[:200]})
            continue

        tempo = round(dur / l["dur"], 3) if l["dur"] > 0 else 0.0
        index.append({
            "id": l["id"], "ok": True, "file": dst.name,
            "tts_dur": round(dur, 3), "slot_dur": l["dur"], "tempo": tempo,
            "over_tempo": tempo > C.TTS["max_tempo"],
        })
        flag = "  ← 超限" if tempo > C.TTS["max_tempo"] else ""
        print(f"[s5]  {i:3d}/{len(targets)} {l['id']} "
              f"{l['dur']:.2f}s→{dur:.2f}s x{tempo:.2f}{flag}")

    (C.F_TTS_DIR / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2)
    )
    over = sum(1 for x in index if x.get("over_tempo"))
    fail = sum(1 for x in index if not x.get("ok"))
    print(f"[s5] 完成 {len(index)-fail} | 失败 {fail} | 超 tempo 限 {over}")
    return index


def main() -> int:
    if not C.F_LINES.exists():
        print("缺少 04_lines.json，请先运行 s4_lines.py", file=sys.stderr)
        return 2
    try:
        voice = L.resolve_voice(C.LANG["target"], C.TTS["voice"])
        tgt = L.norm_code(C.LANG["target"])
    except L.LanguageConfigError as e:
        print(f"[s5] 音色配置有问题，停止：\n{e}", file=sys.stderr)
        return 2
    lines = json.loads(C.F_LINES.read_text())
    print(f"[s5] 语言对 {L.norm_code(C.LANG['source'])}→{tgt} "
          f"({L.target_direction(tgt)})")
    index = asyncio.run(run(lines, voice))
    return 0 if all(x.get("ok") for x in index) else 1


if __name__ == "__main__":
    raise SystemExit(main())