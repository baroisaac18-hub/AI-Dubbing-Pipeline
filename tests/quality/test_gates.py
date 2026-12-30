"""tests/quality/test_gates.py — 质检报告结构、12 项闸门的判定语义、身份绑定。

三层，缺一层就有闸门能静默放行：

  1. 结构：qc_report 必须符合 qc.schema.json，非法结构必须被校验器拒绝。
  2. 判定：12 项闸门逐一喂一个故意做坏的输入，断言是哪一项拦下的、退出码是多少。
     只证明"好输入能过"的测试等于没测。
  3. 身份：没有源片指纹时 S9 必须 BLOCKED（退出码 3），而不是给一份来源不明的 PASS。

判定层用假媒体替身（FakeMedia），不依赖 ffmpeg，CI 可直接跑。

运行：python tests/quality/test_gates.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

tmp = Path(tempfile.mkdtemp(prefix="dubqc_"))
# 必须先隔离目录再 import config：config 在 import 时会创建工作目录
os.environ["DUB_WORK"] = str(tmp / "work")
os.environ["DUB_OUT"] = str(tmp / "out")
os.environ["DUB_MODELS"] = str(tmp / "models")
os.environ["DUB_ROOT"] = str(ROOT)

from pipeline.validators import validate as V  # noqa: E402

sys.path.insert(0, str(ROOT / "skills" / "quality-control"))
import gates as G  # noqa: E402

ok, fail = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {extra}")


def write(obj, name: str) -> Path:
    p = tmp / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


# ================================================================ 1 结构
print("[gates] 1 报告结构（qc.schema.json）")

IDENT = {
    "source_sha256": "a" * 64,
    "config_sha256": "b" * 64,
    "generated_at": "2026-12-30T00:00:00Z",
    "versions": {"python": "3.11.0", "ffmpeg": "ffmpeg version 6", "tesseract": "tesseract 5"},
}
GATE = {"name": "G01_成片存在", "value": 41.3, "threshold": ">0.1 MB", "pass": True}
good = {"identity": IDENT, "overall": "PASS", "gates": [GATE]}
check("合法报告通过校验", V.check_file(write(good, "good.json"), "qc.schema.json") == [])

bad_enum = dict(good, overall="OK")
errs = V.check_file(write(bad_enum, "bad_enum.json"), "qc.schema.json")
check("overall 非法取值被拒", len(errs) > 0, str(errs[:1]))

no_gates = {"identity": IDENT, "overall": "PASS"}
errs = V.check_file(write(no_gates, "no_gates.json"), "qc.schema.json")
check("缺 gates 被拒", any("gates" in e for e in errs), str(errs[:2]))

empty_gates = {"identity": IDENT, "overall": "PASS", "gates": []}
errs = V.check_file(write(empty_gates, "empty.json"), "qc.schema.json")
check("空 gates 被拒(minItems)", any("$.gates" in e and "元素数" in e for e in errs),
      str(errs[:2]))

bad_name = {"identity": IDENT, "overall": "PASS", "gates": [
    {"name": "成片存在", "value": 1, "threshold": "x", "pass": True}]}
errs = V.check_file(write(bad_name, "bad_name.json"), "qc.schema.json")
check("闸门名缺 G##_ 前缀被拒", any("pattern" in e for e in errs), str(errs[:2]))

missing_pass = {"identity": IDENT, "overall": "PASS", "gates": [
    {"name": "G01_成片存在", "value": 1, "threshold": "x"}]}
errs = V.check_file(write(missing_pass, "missing_pass.json"), "qc.schema.json")
check("闸门缺 pass 字段被拒", any("pass" in e for e in errs), str(errs[:2]))

wrong_type = {"identity": IDENT, "overall": "PASS", "gates": [
    {"name": "G01_成片存在", "value": 1, "threshold": "x", "pass": "yes"}]}
errs = V.check_file(write(wrong_type, "wrong_type.json"), "qc.schema.json")
check("pass 非布尔被拒", len(errs) > 0, str(errs[:1]))

no_identity = {"overall": "PASS", "gates": [GATE]}
errs = V.check_file(write(no_identity, "no_identity.json"), "qc.schema.json")
check("缺 identity 被拒", any("identity" in e for e in errs), str(errs[:2]))

bad_sha = dict(good, identity=dict(IDENT, source_sha256="not-a-hash"))
errs = V.check_file(write(bad_sha, "bad_sha.json"), "qc.schema.json")
check("源片指纹格式不对被拒", any("pattern" in e for e in errs), str(errs[:2]))

blocked_report = dict(good, overall="BLOCKED")
check("BLOCKED 是合法结论", V.check_file(write(blocked_report, "blocked.json"),
                                    "qc.schema.json") == [])

doc = (ROOT / "QUALITY_GATES.md").read_text(encoding="utf-8")
missing = [f"G{i:02d}" for i in range(1, 13) if f"G{i:02d}" not in doc]
check("文档覆盖 G01~G12", not missing, f"缺: {missing}")


# ================================================================ 2 判定
print("\n[gates] 2 判定语义（每项闸门喂一个坏输入）")


class FakeMedia:
    """媒体替身：只返回测试要求的值，不碰 ffmpeg。"""

    def __init__(self, dur=10.0, mix_dur=10.0, stats=(0.05, 0.9), size=(1080, 1920)):
        self.dur, self.mix_dur, self.stats, self.size = dur, mix_dur, stats, size

    def duration(self, path):
        return self.mix_dur if str(path).endswith("mix.wav") else self.dur

    def audio_stats(self, path):
        return self.stats

    def video_size(self, path):
        return self.size


def make_ctx(final=True, final_bytes=200_000, probe_dur=10.0, lines=None, tts=None,
             stem=None, mix=True) -> G.Ctx:
    mdir = tmp / "media"
    mdir.mkdir(exist_ok=True)
    f = mdir / "final_1080x1920.mp4"
    if final:
        f.write_bytes(b"\0" * final_bytes)
    elif f.exists():
        f.unlink()
    m = mdir / "07_mix.wav"
    if mix:
        m.write_bytes(b"\0" * 1024)
    elif m.exists():
        m.unlink()
    if lines is None:
        lines = [{"id": "C001", "dubtable": True, "ready": True, "ratio_ok": True},
                 {"id": "C002", "dubtable": True, "ready": True, "ratio_ok": True}]
    if tts is None:
        tts = [{"id": "C001", "ok": True, "over_tempo": False},
               {"id": "C002", "ok": True, "over_tempo": False}]
    if stem is None:
        stem = {"voc_ratio": 0.5}
    return G.Ctx(final=f, probe={"duration": probe_dur, "source_sha256": "a" * 64},
                 lines=lines, tts=tts, stem_stats=stem, mix=m)


def failing(gates) -> list[str]:
    return [g["name"] for g in gates if not g["pass"]]


# 先证明全绿：基线必须能过，否则下面的"坏输入被拒"没有意义
base = G.judge(make_ctx(), FakeMedia())
check("基线：12 项全过、退出码 0", not failing(base) and G.verdict(base) == ("PASS", 0),
      f"{failing(base)} {G.verdict(base)}")
check("基线：闸门数正好 12", len(base) == 12, str(len(base)))

TWO = [{"id": "C001", "dubtable": True, "ready": True, "ratio_ok": True},
       {"id": "C002", "dubtable": True, "ready": True, "ratio_ok": True}]
ELEVEN = [{"id": f"C{i:03d}", "dubtable": True, "ready": True, "ratio_ok": True}
          for i in range(1, 12)]

FAIL_CASES = [
    ("G01_成片存在", dict(final_bytes=1000), FakeMedia(), "成片小于 0.1MB"),
    ("G02_分辨率", dict(), FakeMedia(size=(720, 1280)), "分辨率不是 1080x1920"),
    ("G03_时长", dict(probe_dur=20.0), FakeMedia(), "成片比源片短 10 秒"),
    ("G04_人声RMS", dict(), FakeMedia(stats=(0.001, 0.9)), "人声几乎无声"),
    ("G05_峰值", dict(), FakeMedia(stats=(0.05, 0.99)), "峰值超 0.98"),
    ("G06_未削波", dict(), FakeMedia(stats=(0.05, 0.9995)), "峰值贴顶"),
    ("G07_覆盖率", dict(lines=[{"id": "C001", "dubtable": True, "ready": True, "ratio_ok": True},
                               {"id": "C002", "dubtable": True, "ready": False, "ratio_ok": True}]),
     FakeMedia(), "两句只配了一句"),
    ("G08_长度比异常率", dict(lines=[{"id": "C001", "dubtable": True, "ready": True, "ratio_ok": True},
                                     {"id": "C002", "dubtable": True, "ready": False, "ratio_ok": False}]),
     FakeMedia(), "一半句子长度比异常"),
    ("G09_TTS成功率", dict(tts=[{"id": "C001", "ok": True, "over_tempo": False},
                                {"id": "C002", "ok": False, "over_tempo": False}]),
     FakeMedia(), "一句合成失败"),
    ("G09_TTS成功率", dict(tts=[{"id": "C001", "ok": True, "over_tempo": False}]),
     FakeMedia(), "索引少一句（2 句需配音，只索引 1 句）"),
    ("G10_tempo超限", dict(lines=ELEVEN, tts=[{"id": f"C{i:03d}", "ok": True, "over_tempo": True}
                                              for i in range(1, 12)]),
     FakeMedia(), "11 句超 tempo 上限 10"),
    ("G11_分离人声占比", dict(stem={"voc_ratio": 0.05}), FakeMedia(), "人声占比过低"),
    ("G12_音画偏移", dict(), FakeMedia(mix_dur=9.0), "音轨比画面短 1 秒"),
]

for expect, kwargs, media, why in FAIL_CASES:
    gates = G.judge(make_ctx(**kwargs), media)
    overall, code = G.verdict(gates)
    check(f"{expect} 拦下：{why}", expect in failing(gates) and code == 1,
          f"失败项={failing(gates)} code={code}")

BLOCK_CASES = [
    ("G01_成片存在", dict(final=False), FakeMedia(), "成片不存在"),
    ("G03_时长", dict(probe_dur=0), FakeMedia(), "probe 缺时长"),
    ("G07_覆盖率", dict(lines=[]), FakeMedia(), "没有可配音台词"),
    ("G08_长度比异常率", dict(lines=[]), FakeMedia(), "没有可配音台词"),
    ("G09_TTS成功率", dict(tts=[]), FakeMedia(), "TTS 索引为空"),
    ("G10_tempo超限", dict(tts=[]), FakeMedia(), "TTS 索引为空"),
    ("G11_分离人声占比", dict(stem={}), FakeMedia(), "缺 voc_ratio"),
    ("G12_音画偏移", dict(mix=False), FakeMedia(), "07_mix.wav 不存在"),
]

for expect, kwargs, media, why in BLOCK_CASES:
    gates = G.judge(make_ctx(**kwargs), media)
    overall, code = G.verdict(gates)
    hit = [g for g in gates if g["name"] == expect and g.get("blocked")]
    check(f"{expect} 判 BLOCKED：{why}", bool(hit) and code == 3 and overall == "BLOCKED",
          f"命中={bool(hit)} code={code} overall={overall}")

# 空索引绝不能被当成"没有失败"而放行（这是原实现最危险的一条）
empty_tts = G.judge(make_ctx(tts=[]), FakeMedia())
check("空 TTS 索引不再被算作成功",
      not any(g["name"] == "G09_TTS成功率" and g["pass"] for g in empty_tts))

# 媒体探测抛异常时判 BLOCKED，不抛穿调用方
class BrokenMedia(FakeMedia):
    def audio_stats(self, path):
        raise RuntimeError("ffmpeg 不在 PATH")


broken = G.judge(make_ctx(), BrokenMedia())
check("探测失败判 BLOCKED 而不是崩溃",
      G.verdict(broken)[1] == 3 and "G04_人声RMS" in failing(broken), str(G.verdict(broken)))


# ================================================================ 3 身份
print("\n[gates] 3 身份绑定（没有源片指纹必须 BLOCKED）")

check("合法指纹生成 identity", G.build_identity({"source_sha256": "a" * 64}) is not None)
check("缺指纹返回 None", G.build_identity({}) is None)
check("指纹格式不对返回 None", G.build_identity({"source_sha256": "abc"}) is None)


def run_gates(root: Path, probe: dict | None) -> subprocess.CompletedProcess:
    work, out = root / "work", root / "out"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    if probe is not None:
        (work / "01_probe.json").write_text(json.dumps(probe), encoding="utf-8")
    # 与编排器一致：阶段脚本靠 PYTHONPATH 找到仓库根的 config.py
    env = dict(os.environ, DUB_ROOT=str(root), DUB_WORK=str(work), DUB_OUT=str(out),
               DUB_MODELS=str(root / "models"), PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, str(ROOT / "skills/quality-control/gates.py")],
                          capture_output=True, text=True, env=env, cwd=str(ROOT))


# 3a 没有指纹：退出码 3，不写报告，并清掉上一次的报告
r1 = tmp / "id_missing"
r1.mkdir(exist_ok=True)
(r1 / "out").mkdir(exist_ok=True)
(r1 / "out" / "qc_report.json").write_text('{"overall": "PASS", "gates": []}', encoding="utf-8")
res = run_gates(r1, {"duration": 10.0})
check("缺 source_sha256 时退出码 3", res.returncode == 3, f"rc={res.returncode}")
check("报错点名 source_sha256", "source_sha256" in res.stderr, res.stderr[-120:])
check("旧报告被删除，不会冒充当前结论", not (r1 / "out" / "qc_report.json").exists())

# 3b 有指纹但没有成片：BLOCKED，报告仍要写出且符合 schema
r2 = tmp / "id_ok"
res = run_gates(r2, {"duration": 10.0, "source_sha256": "a" * 64})
rep = r2 / "out" / "qc_report.json"
check("有指纹无成片时退出码 3", res.returncode == 3, f"rc={res.returncode}")
check("BLOCKED 也写出报告", rep.exists())
if rep.exists():
    data = json.loads(rep.read_text(encoding="utf-8"))
    check("报告结论是 BLOCKED", data.get("overall") == "BLOCKED", str(data.get("overall")))
    check("报告带 identity", isinstance(data.get("identity"), dict)
          and data["identity"].get("source_sha256") == "a" * 64)
    check("BLOCKED 报告仍符合 schema", V.check_file(rep, "qc.schema.json") == [],
          str(V.check_file(rep, "qc.schema.json")[:2]))
    check("G01 在报告里被标 blocked",
          any(g["name"] == "G01_成片存在" and g.get("blocked") for g in data.get("gates", [])))

print(f"\n[quality] 通过 {ok} / 失败 {fail}")
sys.exit(0 if fail == 0 else 1)
