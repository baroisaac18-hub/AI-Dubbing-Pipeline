"""s9_qc.py — 12 项质检闸门。

任何一项 FAIL 即整体 FAIL（退出码 1），保证"不绿不出片"。
判断不了的时候是 BLOCKED（退出码 3），不是 PASS：缺输入不等于没问题。

产出 output/qc_report.json：{identity, overall, gates:[{name, value, threshold, pass, blocked, note}]}

identity 绑定"这份报告评的是什么"：源片 sha256、config.py 哈希、UTC 时间戳、
python / ffmpeg / tesseract / onnxruntime 版本。没有它，报告只是一段日志，不能当证据。

identity 里还带两块"这次是怎么跑的"：
  languages  源语言 → 目标语言、OCR 语言包、TTS 音色、长度比边界及其依据
             （measured / heuristic）、译文来源统计
  runtime    推理实际用的 onnxruntime provider（从 06_stems/stats.json 抄来），
             以及请求的与实际的provider 是否一致
两块都是记录，不参与判定：它们回答"这份报告是谁跑出来的"，不是"合不合格"。
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import config as C
from pipeline.runtime import languages as L

SRC_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------- 媒体探测
def ffdur(path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def audio_stats(path) -> tuple[float, float]:
    """返回 (RMS, peak)，0~1 归一化。"""
    import numpy as np
    raw = subprocess.run(
        [C.ffmpeg_bin(), "-v", "error", "-i", str(path),
         "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True, check=True,
    ).stdout
    a = np.frombuffer(raw, dtype=np.float32)
    if a.size == 0:
        return 0.0, 0.0
    return float(np.sqrt((a ** 2).mean())), float(np.abs(a).max())


def video_size(path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    try:
        w, h = out.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except ValueError:
        return 0, 0


class Media:
    """真实媒体探测。测试传入替身即可验证判定逻辑，无需准备真实素材。"""

    def duration(self, path) -> float:
        return ffdur(path)

    def audio_stats(self, path) -> tuple[float, float]:
        return audio_stats(path)

    def video_size(self, path) -> tuple[int, int]:
        return video_size(path)


MEDIA = Media()


# ---------------------------------------------------------------- 数据装载
@dataclass
class Ctx:
    final: Path
    probe: dict
    lines: list
    tts: list
    stem_stats: dict | None
    mix: Path


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # 缺文件、坏 JSON 都走默认值，由对应闸门判 BLOCKED
        return default


def load_ctx(probe: dict | None = None) -> Ctx:
    return Ctx(
        final=C.F_FINAL,
        probe=probe if probe is not None else _read_json(C.F_PROBE, {}),
        lines=_read_json(C.F_LINES, []),
        tts=_read_json(C.F_TTS_DIR / "index.json", []),
        stem_stats=_read_json(C.F_STEM / "stats.json", None),
        mix=C.F_MIX,
    )


# ---------------------------------------------------------------- 身份
def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _first_line(cmd: list[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except Exception:
        return "unavailable"
    line = (r.stdout or r.stderr).strip().splitlines()
    return line[0].strip()[:100] if line else "unavailable"


def _onnxruntime_version() -> str:
    try:
        import onnxruntime as ort
    except Exception:  # noqa: BLE001  没装或装了但加载失败都记 unavailable
        return "unavailable"
    return str(getattr(ort, "__version__", "unknown"))


def tool_versions() -> dict:
    try:
        ff = C.ffmpeg_bin()
    except Exception:
        ff = None
    return {
        "python": sys.version.split()[0],
        "ffmpeg": _first_line([ff, "-version"]) if ff else "unavailable",
        "tesseract": _first_line(["tesseract", "--version"]),
        "onnxruntime": _onnxruntime_version(),
    }


def provider_record() -> dict:
    """S6 实际用的推理 provider。缺失就说缺失，不假装是 CPU。"""
    stats = _read_json(C.F_STEM / "stats.json", None)
    prov = stats.get("provider") if isinstance(stats, dict) else None
    if not isinstance(prov, dict):
        return {
            "provider_used": "unavailable",
            "source": "unknown",
            "accelerated": None,
            "note": "06_stems/stats.json 未记录 provider（S6 没跑，或是改造前的产物）",
        }
    return {
        "provider_used": prov.get("provider_used") or "unknown",
        "source": prov.get("mode") or "unknown",
        "requested": prov.get("selected"),
        "actual": prov.get("actual"),
        "fell_back": prov.get("fell_back"),
        "accelerated": prov.get("accelerated"),
        "available": prov.get("available"),
        "note": prov.get("note", ""),
    }


def _safe(fn) -> str:
    """解析失败不抛穿：记录块写 unresolved + 原因，不让质检整体崩掉。"""
    try:
        return str(fn())
    except Exception as e:  # noqa: BLE001
        return f"unresolved: {str(e)[:120]}"


def language_record() -> dict:
    """语言对与由它推导出来的三样东西，加译文来源统计。"""
    rec = {
        "source": C.LANG["source"],
        "target": C.LANG["target"],
        "target_direction": _safe(lambda: L.target_direction(C.LANG["target"])),
        "ocr_lang": _safe(lambda: L.resolve_ocr_lang(C.LANG["source"], C.OCR["lang"])),
        "voice": _safe(lambda: L.resolve_voice(C.LANG["target"], C.TTS["voice"])),
    }
    try:
        lo, hi = L.resolve_ratio_bounds(
            C.LANG["source"], C.LANG["target"],
            C.LINES["ratio_min"], C.LINES["ratio_max"],
        )
        rec["ratio_bounds"] = [lo, hi]
        rec["ratio_basis"] = L.ratio_basis(
            C.LANG["source"], C.LANG["target"],
            C.LINES["ratio_min"], C.LINES["ratio_max"],
        )
    except Exception as e:  # noqa: BLE001
        rec["ratio_bounds"] = f"unresolved: {str(e)[:120]}"

    counts: dict[str, int] = {}
    lines = _read_json(C.F_LINES, [])
    for line in lines if isinstance(lines, list) else []:
        if not isinstance(line, dict) or not line.get("dubtable"):
            continue
        key = str(line.get("trans_source") or "unknown")
        counts[key] = counts.get(key, 0) + 1
    rec["translation_sources"] = counts
    return rec


def build_identity(probe: dict) -> dict | None:
    """没有源片指纹就返回 None：宁可 BLOCKED，也不要一份来源不明的 PASS。"""
    src_sha = str(probe.get("source_sha256") or "")
    if not SRC_SHA_RE.match(src_sha):
        return None
    return {
        "source_sha256": src_sha,
        "config_sha256": sha256_file(Path(C.__file__)),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "versions": tool_versions(),
        "languages": language_record(),
        "runtime": provider_record(),
    }


# ---------------------------------------------------------------- 判定
def judge(ctx: Ctx, media: Media = MEDIA) -> list[dict]:
    gates: list[dict] = []

    def gate(name, value, threshold, ok, note="", blocked=False):
        gates.append({
            "name": name,
            "value": value,
            "threshold": threshold,
            "pass": bool(ok) and not blocked,
            "blocked": bool(blocked),
            "note": note,
        })

    def safe(fn, *args):
        """探测失败不抛穿，返回 (None, 原因) 交给闸门判 BLOCKED。"""
        try:
            return fn(*args), ""
        except Exception as e:  # noqa: BLE001
            return None, str(e)[:160]

    final_ok = ctx.final.exists()
    need = [l for l in ctx.lines if l.get("dubtable")]

    # 1 存在且非空
    if not final_ok:
        gate("G01_成片存在", "n/a", ">0.1 MB", False, "成片不存在", blocked=True)
        size_mb = None
    else:
        size_mb = ctx.final.stat().st_size / 1024 / 1024
        gate("G01_成片存在", round(size_mb, 2), ">0.1 MB", size_mb > 0.1,
             "" if size_mb > 0.1 else "文件过小，封装可能没写进去")

    # 2 分辨率
    target = f"{C.VIDEO['target_w']}x{C.VIDEO['target_h']}"
    if not final_ok:
        gate("G02_分辨率", "n/a", target, False, "成片不存在", blocked=True)
    else:
        wh, err = safe(media.video_size, ctx.final)
        if wh is None:
            gate("G02_分辨率", "n/a", target, False, f"读不到画面尺寸: {err}", blocked=True)
        else:
            w, h = wh
            gate("G02_分辨率", f"{w}x{h}", target, (w, h) == (C.VIDEO["target_w"], C.VIDEO["target_h"]),
                 "" if (w, h) == (C.VIDEO["target_w"], C.VIDEO["target_h"]) else "裁切或缩放参数不对")

    # 3 时长与源片一致（±0.5s）
    tol = 0.5
    d_out, derr = (None, "成片不存在") if not final_ok else safe(media.duration, ctx.final)
    src_d = ctx.probe.get("duration", 0) if isinstance(ctx.probe, dict) else 0
    if not src_d:
        gate("G03_时长", "n/a", f"差<= {tol}s", False,
             "01_probe.json 缺 duration，无法与源片比对", blocked=True)
    elif d_out is None:
        gate("G03_时长", "n/a", f"差<= {tol}s", False, f"读不到成片时长: {derr}", blocked=True)
    else:
        drift = abs(d_out - src_d)
        gate("G03_时长", f"out={d_out:.2f} src={src_d:.2f}", f"差<= {tol}s", drift <= tol,
             "" if drift <= tol else "音轨被截断或补齐失败")

    # 4~6 电平
    stats, serr = (None, "成片不存在") if not final_ok else safe(media.audio_stats, ctx.final)
    rms, peak = stats if stats else (None, None)
    if rms is None:
        note = "成片不存在" if not final_ok else f"读不到音轨电平: {serr}"
        gate("G04_人声RMS", "n/a", f">= {C.QC['min_voice_rms']}", False, note, blocked=True)
        gate("G05_峰值", "n/a", f"<= {C.QC['max_voice_peak']}", False, note, blocked=True)
        gate("G06_未削波", "n/a", "< 0.999", False, note, blocked=True)
    else:
        gate("G04_人声RMS", round(rms, 4), f">= {C.QC['min_voice_rms']}",
             rms >= C.QC["min_voice_rms"], "" if rms >= C.QC["min_voice_rms"] else "人声过轻或没混进去")
        gate("G05_峰值", round(peak, 3), f"<= {C.QC['max_voice_peak']}",
             peak <= C.QC["max_voice_peak"], "" if peak <= C.QC["max_voice_peak"] else "电平过高，有削波风险")
        gate("G06_未削波", round(peak, 3), "< 0.999", peak < 0.999,
             "" if peak < 0.999 else "硬削波，回 S7 降增益")

    # 7 配音覆盖率
    if not need:
        gate("G07_覆盖率", "n/a", f">= {C.QC['min_coverage']}", False,
             "04_lines.json 没有可配音台词，覆盖率无从计算", blocked=True)
    else:
        ready = [l for l in need if l.get("ready")]
        cov = len(ready) / len(need)
        gate("G07_覆盖率", round(cov, 3), f">= {C.QC['min_coverage']}",
             cov >= C.QC["min_coverage"], "" if cov >= C.QC["min_coverage"] else "有台词没配上音")

    # 8 译文长度比异常占比
    if not need:
        gate("G08_长度比异常率", "n/a", f"<= {C.QC['max_ratio_violation']}", False,
             "04_lines.json 没有可配音台词，比例无从计算", blocked=True)
    else:
        bad = [l for l in need if not l.get("ratio_ok")]
        bad_r = len(bad) / len(need)
        gate("G08_长度比异常率", round(bad_r, 3), f"<= {C.QC['max_ratio_violation']}",
             bad_r <= C.QC["max_ratio_violation"],
             "" if bad_r <= C.QC["max_ratio_violation"] else "译文长度跑偏")

    # 9 TTS 全部成功，且句数与需配音句一致
    if not ctx.tts:
        gate("G09_TTS成功率", "n/a", "全部成功且句数一致", False,
             "05_tts/index.json 缺失或为空，无法判定", blocked=True)
    elif not need:
        gate("G09_TTS成功率", f"{len(ctx.tts)} 句", "全部成功且句数一致", False,
             "04_lines.json 没有可配音台词，无法核对句数", blocked=True)
    else:
        failed = [t for t in ctx.tts if not t.get("ok")]
        same_count = len(ctx.tts) == len(need)
        note = ""
        if failed:
            note = f"失败 {len(failed)} 句: {','.join(str(t.get('id')) for t in failed[:6])}"
        elif not same_count:
            note = f"索引 {len(ctx.tts)} 句 ≠ 需配音 {len(need)} 句，有句子没进索引"
        gate("G09_TTS成功率", f"{len(ctx.tts) - len(failed)}/{len(ctx.tts)}",
             "全部成功且句数一致", not failed and same_count, note)

    # 10 tempo 超限句数
    if not ctx.tts:
        gate("G10_tempo超限", "n/a", "<= 10 句", False,
             "05_tts/index.json 缺失或为空，无法判定", blocked=True)
    else:
        over = [t for t in ctx.tts if t.get("over_tempo")]
        gate("G10_tempo超限", len(over), "<= 10 句", len(over) <= 10,
             "" if len(over) <= 10 else "语速被过度压缩")

    # 11 人声占比（分离有效性）
    vr = ctx.stem_stats.get("voc_ratio") if isinstance(ctx.stem_stats, dict) else None
    if vr is None:
        gate("G11_分离人声占比", "n/a", "0.15~0.85", False,
             "06_stems/stats.json 缺失或缺 voc_ratio", blocked=True)
    else:
        gate("G11_分离人声占比", vr, "0.15~0.85", 0.15 <= vr <= 0.85,
             "" if 0.15 <= vr <= 0.85 else "分离无效")

    # 12 音画时长一致
    if not final_ok:
        gate("G12_音画偏移", "n/a", f"<= {C.QC['max_av_drift_ms']}ms", False,
             "成片不存在", blocked=True)
    elif not ctx.mix.exists():
        gate("G12_音画偏移", "n/a", f"<= {C.QC['max_av_drift_ms']}ms", False,
             "07_mix.wav 不存在", blocked=True)
    else:
        a_dur, aerr = safe(media.duration, ctx.mix)
        if a_dur is None or d_out is None:
            gate("G12_音画偏移", "n/a", f"<= {C.QC['max_av_drift_ms']}ms", False,
                 f"读不到时长: {aerr or derr}", blocked=True)
        else:
            drift_ms = abs(a_dur - d_out) * 1000
            gate("G12_音画偏移", round(drift_ms, 1), f"<= {C.QC['max_av_drift_ms']}ms",
                 drift_ms <= C.QC["max_av_drift_ms"],
                 "" if drift_ms <= C.QC["max_av_drift_ms"] else "封装截断或音画漂移")

    return gates


def verdict(gates: list[dict]) -> tuple[str, int]:
    """BLOCKED 优先于 FAIL：判断不了就不能给出结论。"""
    if any(g.get("blocked") for g in gates):
        return "BLOCKED", 3
    if any(not g.get("pass") for g in gates):
        return "FAIL", 1
    return "PASS", 0


def main() -> int:
    probe = _read_json(C.F_PROBE, {})
    ident = build_identity(probe if isinstance(probe, dict) else {})
    if ident is None:
        print("BLOCKED: 缺少源片指纹 source_sha256（01_probe.json 缺失或由旧版 s1 生成），"
              "无法证明这份报告评的是哪条源片。重跑 S1 再质检。", file=sys.stderr)
        if C.F_QC.exists():
            C.F_QC.unlink()
            print(f"已删除上一次的 {C.F_QC.name}，避免旧报告被当成当前结论", file=sys.stderr)
        return 3

    gates = judge(load_ctx(probe))
    overall, code = verdict(gates)
    report = {"identity": ident, "overall": overall, "gates": gates}
    C.F_QC.write_text(json.dumps(report, ensure_ascii=False, indent=2))

    for g in gates:
        mark = "?" if g.get("blocked") else ("✔" if g["pass"] else "✘")
        note = f"  {g['note']}" if g.get("note") else ""
        print(f"  {mark} {g['name']:<18} {str(g['value']):<18} 需 {g['threshold']}{note}")
    lang, rt = ident["languages"], ident["runtime"]
    print(f"\n[s9] 源片 {ident['source_sha256'][:12]} · config {ident['config_sha256'][:12]} · "
          f"{ident['generated_at']}")
    print(f"[s9] 语言对 {lang['source']}→{lang['target']} ({lang['target_direction']}) · "
          f"OCR {lang['ocr_lang']} · 音色 {lang['voice']} · "
          f"长度比 {lang['ratio_bounds']}（{lang.get('ratio_basis')}）")
    print(f"[s9] 推理 {rt['provider_used']}"
          f"{'（已加速）' if rt.get('accelerated') else ''} · "
          f"译文来源 {lang['translation_sources'] or '(无)'}")
    print(f"[s9] 总体: {overall}  → {C.F_QC}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
