"""tests/integration/test_offline_flow.py — 数据契约贯通测试（无媒体）。

模拟 S2 的输出，依次跑 S3 → S4，并逐段用 pipeline/schemas 校验产物，
证明"阶段间契约"是闭合的。不涉及 ffmpeg / tesseract / 模型。

运行：python tests/integration/test_offline_flow.py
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

tmp = Path(tempfile.mkdtemp(prefix="dubint_"))
work, out = tmp / "work", tmp / "out"
work.mkdir(parents=True, exist_ok=True)
out.mkdir(parents=True, exist_ok=True)

ENV = dict(os.environ, PYTHONPATH=str(ROOT), DUB_WORK=str(work),
           DUB_OUT=str(out), DUB_ROOT=str(ROOT))

ok, fail = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {extra}")


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / script), *args],
                          capture_output=True, text=True, env=ENV, cwd=str(ROOT))


# ---------- 构造 S2 产物（模拟 OCR 结果） ----------
ocr = [
    {"start": 1.0, "end": 2.6, "text": "你为什么找我妈要200万", "score": 0.92},
    {"start": 2.8, "end": 4.2, "text": "因为我是债主", "score": 0.90},
    {"start": 4.4, "end": 5.4, "text": "剧情纯属虚构", "score": 0.88},
    {"start": 5.6, "end": 7.0, "text": "你王八蛋", "score": 0.87},
]
(work / "02_ocr.json").write_text(json.dumps(ocr, ensure_ascii=False), encoding="utf-8")

print("[integration] S2 产物 schema")
from pipeline.validators import validate as V  # noqa: E402

errs = V.check_file(work / "02_ocr.json", "ocr.schema.json")
check("02_ocr 契约成立", errs == [], str(errs[:2]))

# ---------- S3 ----------
print("[integration] S3 -> 03_cards")
r = run("skills/subtitle-processing/cards.py")
check("S3 退出码 0", r.returncode == 0, r.stderr[-200:])
errs = V.check_file(work / "03_cards.json", "cards.schema.json")
check("03_cards 契约成立", errs == [], str(errs[:2]))

cards = json.loads((work / "03_cards.json").read_text())["cards"]
check("卡数与 OCR 条数一致", len(cards) == len(ocr), f"{len(cards)} vs {len(ocr)}")
check("ID 连续", [c["id"] for c in cards] == [f"C{i:03d}" for i in range(1, len(cards) + 1)])

# ---------- S4：先缺译，应失败 ----------
print("[integration] S4 缺译应阻塞")
r = run("skills/arabic-localization/localize.py")
check("缺译时退出码非 0", r.returncode != 0)
errs = V.check_file(work / "04_lines.json", "lines.schema.json")
check("04_lines 契约成立（缺译不影响结构）", errs == [], str(errs[:2]))
lines = json.loads((work / "04_lines.json").read_text())
check("免责声明被标不可配音",
      all(not l["dubtable"] for l in lines if "剧情" in l["zh"]))

# ---------- S4：补齐译文后应通过 ----------
print("[integration] S4 补齐译文应放行")
id_map = {c["id"]: c["text"] for c in cards}
trans = []
for cid, zh in id_map.items():
    if "剧情" in zh:
        continue
    # 按 2 倍字符数构造合规阿语占位，保证 ratio 落在 1.0~3.2
    trans.append(f"{cid}\t" + "ا" * max(4, int(len(zh) * 2)))
(work / "04_trans.tsv").write_text("\n".join(trans) + "\n", encoding="utf-8")

r = run("skills/arabic-localization/localize.py")
check("补齐后退出码 0", r.returncode == 0, r.stderr[-200:])
lines = json.loads((work / "04_lines.json").read_text())
need = [l for l in lines if l["dubtable"]]
ready = [l for l in lines if l["ready"]]
check("全部需配音句就绪", len(ready) == len(need), f"{len(ready)}/{len(need)}")

# ---------- 编排器 dry-run ----------
print("[integration] 编排器 dry-run")
r = run("pipeline/orchestration/orchestrator.py", "dummy.mp4", "--dry-run")
# 源文件不存在时应报错退出（这正是我们要的：不做无输入的空跑）
check("不存在源片时被拒", r.returncode != 0)

r = subprocess.run(
    [sys.executable, "-m", "pipeline.orchestration.orchestrator", str(tmp / "dummy.mp4"),
     "--dry-run"],
    capture_output=True, text=True, env=ENV, cwd=str(ROOT),
)
check("不存在源片时被拒(module)", r.returncode != 0)

# ---------- stages 注册表完整性 ----------
print("[integration] 阶段注册表")
from pipeline.orchestration import stages as S  # noqa: E402

check("注册 9 个阶段", len(S.STAGES) == 9, str(len(S.STAGES)))
check("阶段键连续", S.KEYS == [f"s{i}" for i in range(1, 10)])
missing = [s.key for s in S.STAGES if not (ROOT / "skills" / s.skill / s.module).exists()]
check("每个阶段实现存在", not missing, f"缺: {missing}")
no_doc = [s.key for s in S.STAGES if not (ROOT / "skills" / s.skill / "SKILL.md").exists()]
check("每个 skill 有 SKILL.md", not no_doc, f"缺: {no_doc}")

# ---------- 编排器：退出码 0 但没有产物必须判 BLOCKED ----------
print("[integration] 编排器产物检查")
empty = tmp / "empty_work"
empty.mkdir(parents=True, exist_ok=True)
os.environ["DUB_WORK"] = str(empty)
os.environ["DUB_OUT"] = str(tmp / "empty_out")
os.environ["DUB_ROOT"] = str(ROOT)
from pipeline.orchestration import orchestrator as O  # noqa: E402

check("没有 03_cards.json 时 s3 产物缺失", not O.artifact_present("s3"))
check("没有成片时 s8 产物缺失", not O.artifact_present("s8"))
check("未知阶段没有产物", not O.artifact_present("s99"))
(empty / "03_cards.json").write_text("{}", encoding="utf-8")
check("写出 03_cards.json 后 s3 产物存在", O.artifact_present("s3"))
(empty / "03_cards.json").write_text("", encoding="utf-8")
check("零字节产物不算完成", not O.artifact_present("s3"))

print(f"\n[integration] 通过 {ok} / 失败 {fail}")
sys.exit(0 if fail == 0 else 1)