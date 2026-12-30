"""orchestrator.py — 九阶段编排器。

用法（在仓库根目录执行）：
  python -m pipeline.orchestration.orchestrator <source.mp4>
  python -m pipeline.orchestration.orchestrator <source.mp4> --from s5
  python -m pipeline.orchestration.orchestrator <source.mp4> --only s9
  python -m pipeline.orchestration.orchestrator <source.mp4> --dry-run

原则：
  - 失败即停，不跳过闸门。
  - 每阶段结束后先确认它声明的产物真的写出来了；退出码 0 但没有产物 = BLOCKED（退出码 3）。
    "跑完了"和"有产出"是两件事，只有后者算完成。
  - 再用 pipeline.validators 校验其 JSON 产物，schema 不过等同于失败。
  - S4 缺译属于"需人工介入"，默认阻塞；--allow-s4-warn 可放行（不推荐）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import config as C  # noqa: E402
from pipeline.orchestration import stages as S  # noqa: E402
from pipeline.validators import validate as V  # noqa: E402

# 阶段 -> 它必须写出的产物（用 config 的路径，环境变量覆盖后依然指向真实位置）
ARTIFACTS = {
    "s1": C.F_PROBE,
    "s2": C.F_OCR,
    "s3": C.F_CARDS,
    "s4": C.F_LINES,
    "s5": C.F_TTS_DIR / "index.json",
    "s6": C.F_STEM / "inst.wav",
    "s7": C.F_MIX,
    "s8": C.F_FINAL,
    "s9": C.F_QC,
}

# 阶段 -> 需要校验的 (数据文件, schema)；None 表示成片报告
SCHEMA_MAP = {
    "s1": ("01_probe.json", "probe.schema.json"),
    "s2": ("02_ocr.json", "ocr.schema.json"),
    "s3": ("03_cards.json", "cards.schema.json"),
    "s4": ("04_lines.json", "lines.schema.json"),
    "s9": (None, "qc.schema.json"),
}


def env_for_child() -> dict:
    e = dict(os.environ)
    e["PYTHONPATH"] = str(ROOT) + os.pathsep + e.get("PYTHONPATH", "")
    return e


def artifact_present(key: str) -> bool:
    """退出码 0 只是"没报错"，产物存在且非空才是"做完了"。"""
    p = ARTIFACTS.get(key)
    if p is None:
        return False
    p = Path(p)
    return p.exists() and p.stat().st_size > 0


def validate_stage(key: str) -> list[str]:
    if key not in SCHEMA_MAP:
        return []
    fname, schema = SCHEMA_MAP[key]
    target = C.F_QC if fname is None else (C.WORK / fname)
    return V.check_file(target, schema)


def run_stage(st: S.Stage, src: str) -> tuple[int, float]:
    mod = ROOT / "skills" / st.skill / st.module
    if not mod.exists():
        print(f"✘ 缺少实现: {mod}", file=sys.stderr)
        return 127, 0.0
    cmd = [sys.executable, str(mod)] + ([src] if st.needs_src else [])
    bar = "=" * 66
    print(f"\n{bar}\n▶ {st.key} · {st.title}  [{st.skill}]\n{bar}")
    t0 = time.time()
    r = subprocess.run(cmd, cwd=str(ROOT), env=env_for_child())
    return r.returncode, time.time() - t0


def _dump(report: list) -> None:
    p = C.WORK / "orchestration_report.json"
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="九阶段配音重制流水线（语言对由 config.LANG 决定，默认 zh→ar）"
    )
    ap.add_argument("src", help="源视频路径")
    ap.add_argument("--from", dest="frm", default="s1", choices=["all"] + S.KEYS)
    ap.add_argument("--only", default=None, choices=S.KEYS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-s4-warn", action="store_true")
    ap.add_argument("--skip-schema", action="store_true")
    a = ap.parse_args()

    src = str(Path(a.src).expanduser().resolve())
    if not Path(src).exists():
        print(f"源文件不存在: {src}", file=sys.stderr)
        return 2

    if a.only:
        todo = [S.get(a.only)]
    else:
        start = 0 if a.frm in ("all", "s1") else S.KEYS.index(a.frm)
        todo = list(S.STAGES[start:])

    print(f"源片: {src}")
    print(f"计划: {' -> '.join(s.key for s in todo)}")
    if a.dry_run:
        for s in todo:
            print(f"  {s.key} {s.title:<12} {s.skill}/{s.module}  -> {s.produces}")
        return 0

    report = []
    for st in todo:
        rc, dt = run_stage(st, src)
        entry = {"stage": st.key, "rc": rc, "sec": round(dt, 1)}
        if rc != 0:
            report.append(entry)
            print(f"◀ {st.key} FAIL({rc}) {dt:.1f}s")
            if st.key == "s4" and a.allow_s4_warn:
                print("[orch] S4 告警，按 --allow-s4-warn 继续")
                continue
            _dump(report)
            print(f"\n✘ 停在 {st.key}，修复后 --from {st.key} 续跑", file=sys.stderr)
            return rc

        if not artifact_present(st.key):
            entry["artifact"] = "MISSING"
            report.append(entry)
            _dump(report)
            print(f"◀ {st.key} 退出码 0，但没有写出 {ARTIFACTS.get(st.key)}", file=sys.stderr)
            print(f"\n✘ 停在 {st.key}：无产物（BLOCKED），不当作通过", file=sys.stderr)
            return 3
        entry["artifact"] = "OK"

        if not a.skip_schema:
            errs = validate_stage(st.key)
            entry["schema"] = "OK" if not errs else errs
            if errs:
                report.append(entry)
                print(f"◀ {st.key} schema 校验失败:", file=sys.stderr)
                for e in errs[:8]:
                    print(f"   - {e}", file=sys.stderr)
                _dump(report)
                return 3
        report.append(entry)
        print(f"◀ {st.key} OK {dt:.1f}s")

    _dump(report)
    print("\n✔ 九阶段全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())