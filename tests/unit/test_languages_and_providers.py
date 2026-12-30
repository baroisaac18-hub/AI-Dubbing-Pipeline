"""tests/unit/test_languages_and_providers.py — 语言对与推理设备选择的纯逻辑测试。

覆盖本次改造的三块新逻辑，全部不需要 GPU / ffmpeg / tesseract / 网络：

  1. provider 选择：自动顺序、无 GPU 时静默退回 CPU、显式覆盖不可用时报错、
     以及"会话实际用了哪个"与"请求了哪个"不一致时要看得出来。
  2. 每语言的 OCR 语言包与 TTS 音色：查表、显式覆盖、未收录语言报错、缺语言包报错。
  3. 每目标语言的长度比边界：至少两种目标语言各按自己的边界判定，
     以及默认的 zh→ar 行为逐字节不变。
  4. 译文来源 fail-closed：默认只认人给的译稿；开了模型补译但没 key 就报错，
     绝不凭空造译文。

运行：python tests/unit/test_languages_and_providers.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

tmp = Path(tempfile.mkdtemp(prefix="dublang_"))
os.environ["DUB_WORK"] = str(tmp / "work")
os.environ["DUB_OUT"] = str(tmp / "out")
os.environ["DUB_MODELS"] = str(tmp / "models")
os.environ["DUB_ROOT"] = str(ROOT)
os.environ.pop("DUB_TRANSLATE_API_KEY", None)

import config as C  # noqa: E402
from pipeline.runtime import languages as L  # noqa: E402
from pipeline.runtime import providers as P  # noqa: E402

sys.path.insert(0, str(ROOT / "skills" / "arabic-localization"))
sys.path.insert(0, str(ROOT / "skills" / "quality-control"))
sys.path.insert(0, str(ROOT / "skills" / "subtitle-extraction"))
import gates as G  # noqa: E402
import localize as LOC  # noqa: E402
import ocr as OCR  # noqa: E402

ok, fail = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {extra}")


def raises(fn, exc=Exception) -> str:
    """返回异常信息；没抛或抛错类型都返回空串。"""
    try:
        fn()
    except exc as e:
        return str(e)
    except Exception:  # noqa: BLE001
        return ""
    return ""


CPU, CUDA, DML, CORE = (P.CPU, "CUDAExecutionProvider",
                        "DmlExecutionProvider", "CoreMLExecutionProvider")

# ================================================================ 1 provider
print("[lang] 1 推理设备选择（onnxruntime execution provider）")

p = P.select(None, [CPU])
check("只有 CPU 时选 CPU", p["selected"] == [CPU], str(p["selected"]))
check("只有 CPU 时不标记加速", p["accelerated"] is False)
check("只有 CPU 时 mode=auto", p["mode"] == "auto")
check("只有 CPU 时说明里写了按 CPU 运行", "CPU" in p["note"], p["note"])

p = P.select(None, [CUDA, CPU])
check("有 CUDA 时 CUDA 优先，CPU 兜底", p["selected"] == [CUDA, CPU], str(p["selected"]))
check("有 CUDA 时标记加速", p["accelerated"] is True)

check("有 DirectML 时选 DirectML",
      P.select(None, [DML, CPU])["selected"] == [DML, CPU])
check("有 CoreML 时选 CoreML",
      P.select(None, [CORE, CPU])["selected"] == [CORE, CPU])
check("CUDA 优先于 DirectML/CoreML",
      P.select(None, [CORE, DML, CUDA, CPU])["selected"] == [CUDA, CPU])
check("get_available_providers 顺序不影响偏好",
      P.select(None, [CPU, CORE, CUDA])["selected"] == [CUDA, CPU])
check("空可用表也按 CPU 请求",
      P.select(None, [])["selected"] == [CPU])

p = P.select("cpu", [CUDA, CPU])
check("显式 cpu 覆盖自动选择", p["selected"] == [CPU] and p["mode"] == "config")
check("显式 cpu 时不标记加速", p["accelerated"] is False)

check("别名 cuda 解析成 CUDAExecutionProvider",
      P.select(["cuda"], [CUDA, CPU])["selected"] == [CUDA, CPU])
check("显式 CUDA 时末尾补 CPU 兜底",
      P.select([CUDA], [CUDA, CPU])["selected"] == [CUDA, CPU])

msg = raises(lambda: P.select(["cuda"], [CPU]), P.ProviderConfigError)
check("显式点名不可用的 provider 报错而不是降级", bool(msg), msg)
check("报错里写出当前可用的 provider", CPU in msg, msg)
check("报错里给出装 onnxruntime-gpu 的提示", "onnxruntime-gpu" in msg, msg)
check("未知 provider 名报错",
      bool(raises(lambda: P.select(["tpu"], [CPU]), P.ProviderConfigError)))

# 会话实际加载的才是真相
rec = P.record_actual(P.select(None, [CUDA, CPU]), [CPU])
check("请求 CUDA 实际 CPU 时 provider_used=CPU", rec["provider_used"] == CPU, str(rec))
check("请求与实际不一致时 fell_back=True", rec["fell_back"] is True)
check("回退后不再标记加速", rec["accelerated"] is False)
check("回退原因写进 note", "CUDA" in rec["note"], rec["note"])

rec = P.record_actual(P.select(None, [CUDA, CPU]), [CUDA, CPU])
check("实际 CUDA 时 fell_back=False", rec["fell_back"] is False)
check("实际 CUDA 时标记加速", rec["accelerated"] is True)

check("available_providers() 总是返回列表", isinstance(P.available_providers(), list))
real = P.select(C.SEPARATE["providers"], P.available_providers())
check("默认配置（自动）总能算出 providers", bool(real["selected"]), str(real))

# ================================================================ 2 OCR 语言包
print("\n[lang] 2 每语言 OCR 语言包")

check("zh → chi_sim", L.resolve_ocr_lang("zh") == "chi_sim")
check("zh-TW → chi_tra", L.resolve_ocr_lang("zh-TW") == "chi_tra")
check("zh_CN → chi_sim", L.resolve_ocr_lang("zh_CN") == "chi_sim")
check("ar → ara", L.resolve_ocr_lang("ar") == "ara")
check("en → eng", L.resolve_ocr_lang("en") == "eng")
check("ja → jpn", L.resolve_ocr_lang("ja") == "jpn")
check("显式覆盖优先于查表", L.resolve_ocr_lang("zh", "eng") == "eng")
check("未收录源语言报错并指向 config.OCR",
      "config.OCR" in raises(lambda: L.resolve_ocr_lang("xx"), L.LanguageConfigError))

L.check_lang_pack("chi_sim", ["chi_sim", "eng"])
check("语言包已安装时不报错", True)

msg = raises(lambda: L.check_lang_pack("chi_sim", ["eng"]), L.LanguagePackError)
check("缺语言包时抛 LanguagePackError", bool(msg))
check("缺包报错给出 apt 安装命令", "tesseract-ocr-chi-sim" in msg, msg)
check("缺包报错列出已安装的包", "eng" in msg, msg)

msg = raises(lambda: L.check_lang_pack("eng+ara", ["eng"]), L.LanguagePackError)
check("多语言只报缺的那个", "ara" in msg and "eng," not in msg.split("已安装")[0], msg)

check("中文 OCR 词块不加空格", L.token_joiner("zh") == "")
check("日文 OCR 词块不加空格", L.token_joiner("ja") == "")
check("英文 OCR 词块用空格拼", L.token_joiner("en") == " ")
check("阿语 OCR 词块用空格拼", L.token_joiner("ar") == " ")
check("中文词块拼成连续文本", OCR.join_words(["你", "好", "吗"], "zh") == "你好吗")
check("英文词块保留词间空格",
      OCR.join_words(["Because", "I", "am"], "en") == "Because I am")
check("阿语词块保留词间空格",
      OCR.join_words(["لأنني", "الدائن"], "ar") == "لأنني الدائن")
check("词块里的多余空白被压平",
      OCR.join_words([" a ", "  b "], "en") == "a b")

# ================================================================ 3 TTS 音色
print("\n[lang] 3 每语言 TTS 音色")

check("ar 默认音色保持原值", L.resolve_voice("ar") == "ar-SA-HamedNeural")
check("en 有默认音色", L.resolve_voice("en") == "en-US-GuyNeural")
check("ja 有默认音色", L.resolve_voice("ja") == "ja-JP-KeitaNeural")
check("显式覆盖音色", L.resolve_voice("ar", "ar-SA-ZariyahNeural") == "ar-SA-ZariyahNeural")
check("覆盖的音色名不合格式时报错",
      bool(raises(lambda: L.resolve_voice("ar", "Hamed"), L.LanguageConfigError)))
msg = raises(lambda: L.resolve_voice("xx"), L.LanguageConfigError)
check("未收录目标语言报错并指向 config.TTS", "config.TTS" in msg, msg)
check("音色表里每个值都符合 edge-tts 命名",
      all(L._VOICE_RE.match(v) for v in L.EDGE_VOICES.values()),
      str([v for v in L.EDGE_VOICES.values() if not L._VOICE_RE.match(v)]))

# ================================================================ 4 长度比
print("\n[lang] 4 长度比边界：先按语言对查，再退回目标语言表")

# 默认语言对 zh→ar 必须逐字节不变
check("zh→ar 边界保持 1.0~3.2", L.resolve_ratio_bounds("zh", "ar") == (1.0, 3.2))
check("zh→ar 的依据是 pair", L.ratio_basis("zh", "ar") == "pair")

# 两个实测对
check("en→ar 用实测值 0.4~1.0", L.resolve_ratio_bounds("en", "ar") == (0.4, 1.0))
check("en→ar 的依据是 pair", L.ratio_basis("en", "ar") == "pair")
check("实测对记录在案",
      L.RATIO_PAIRS_MEASURED == frozenset({("zh", "ar"), ("en", "ar")}),
      str(L.RATIO_PAIRS_MEASURED))

# 邻居语言对各自有值，且与"只按目标语言"不同
for _src, _tgt in [("zh", "en"), ("en", "zh"), ("ja", "ar"), ("es", "fr")]:
    _pair = L.resolve_ratio_bounds(_src, _tgt)
    _target_only = L.ratio_bounds(_tgt)
    check(f"{_src}→{_tgt} 有专门边界", L.pair_ratio_bounds(_src, _tgt) == _pair)
    check(f"{_src}→{_tgt} 与目标语言表不同（说明确实按对收紧/放宽）",
          _pair != _target_only, f"{_pair} vs {_target_only}")

# 未收录的语言对退回目标语言表，并在依据里如实标 target
check("zh→es 退回目标语言表", L.resolve_ratio_bounds("zh", "es") == L.ratio_bounds("es"))
check("退回时依据记为 target", L.ratio_basis("zh", "es") == "target")
msg = raises(lambda: L.resolve_ratio_bounds("xx", "yy"), L.LanguageConfigError)
check("两边都查不到时报错", bool(msg), msg)
check("查不到时报错列出已收录的语言对", "zh->ar" in msg, msg)
check("查不到时报错指向 config.LINES", "config.LINES" in msg, msg)

# 显式覆盖优先级最高
check("显式成对覆盖生效", L.resolve_ratio_bounds("en", "ar", 0.4, 1.6) == (0.4, 1.6))
check("显式覆盖的依据记为 config", L.ratio_basis("en", "ar", 0.4, 1.6) == "config")
check("显式覆盖压过语言对表",
      L.resolve_ratio_bounds("zh", "ar", 1.2, 2.8) == (1.2, 2.8))
check("只给 min 视为配置错误",
      bool(raises(lambda: L.resolve_ratio_bounds("zh", "ar", 1.2, None),
                  L.LanguageConfigError)))
check("min > max 报错",
      bool(raises(lambda: L.resolve_ratio_bounds("zh", "ar", 3.0, 2.0),
                  L.LanguageConfigError)))

SRC = "因为我是债主"          # 6 字符
check("zh→ar 合规句通过（既有行为）", LOC.ratio_ok(SRC, "لأنني الدائن")[0] is True)
check("zh→ar 过长句被拒（既有行为）",
      LOC.ratio_ok(SRC, "لأنني الدائن، وأنا أقرر المبلغ لوحدي.")[0] is False)

EN_TXT = "Because I am the creditor"
ok_en, r_en = LOC.ratio_ok(SRC, EN_TXT, "en", "zh")
check("zh→en 4.17 落在语言对边界内", ok_en is True, f"ratio={r_en}")
ok_ar, r_ar = LOC.ratio_ok(SRC, EN_TXT, "ar", "zh")
check("同一句按 zh→ar 边界会被拒（边界随语言对变）", ok_ar is False, f"ratio={r_ar}")
check("两种目标语言算出的比值相同、结论不同", r_en == r_ar == 4.17, f"{r_en}/{r_ar}")

JA_TXT = "私は債権者だから"
check("zh→ja 1.33 落在语言对边界内", LOC.ratio_ok(SRC, JA_TXT, "ja", "zh")[0] is True)
check("zh→ja 的比值与 en 判定互不影响",
      LOC.ratio_ok(SRC, JA_TXT, "ja", "zh")[1] == 1.33)

# 实测的 en→ar 场景：只按目标语言查会误杀，按语言对查才对
EN_SRC = "Because I am the creditor"     # 25 字符
AR_TGT = "لأنني الدائن"                  # 12 字符
r_pair = len(AR_TGT) / len(EN_SRC)
check("en→ar 实测样本 0.48 通过", LOC.ratio_ok(EN_SRC, AR_TGT, "ar", "en")[0] is True,
      f"ratio={r_pair:.2f}")
check("同一样本按 ar 目标表(1.0~3.2)会被误杀（这就是要按对查的原因）",
      not (L.ratio_bounds("ar")[0] <= r_pair <= L.ratio_bounds("ar")[1]),
      f"ratio={r_pair:.2f}")
check("en→ar 的边界确实比目标语言表宽",
      L.resolve_ratio_bounds("en", "ar")[0] < L.ratio_bounds("ar")[0])

ZH_TGT = "因为我是债主"                   # 6 字符
r_ez = len(ZH_TGT) / len(EN_SRC)
check("en→zh 0.24 通过", LOC.ratio_ok(EN_SRC, ZH_TGT, "zh", "en")[0] is True,
      f"ratio={r_ez:.2f}")
check("en→zh 按 zh 目标表(0.8~2.0)会被误杀",
      not (L.ratio_bounds("zh")[0] <= r_ez <= L.ratio_bounds("zh")[1]),
      f"ratio={r_ez:.2f}")

ES_SRC = "El precio es demasiado alto"
FR_TGT = "Le prix est trop élevé"
check("es→fr 通过", LOC.ratio_ok(ES_SRC, FR_TGT, "fr", "es")[0] is True,
      f"ratio={len(FR_TGT)/len(ES_SRC):.2f}")
JA_SRC = "私は債権者だから"
check("ja→ar 通过", LOC.ratio_ok(JA_SRC, AR_TGT, "ar", "ja")[0] is True,
      f"ratio={len(AR_TGT)/len(JA_SRC):.2f}")

check("双向控制符不影响长度比（与不带控制符同值）",
      LOC.ratio_ok(SRC, "\u200fلأنني الدائن\u200f", "ar", "zh")[1]
      == LOC.ratio_ok(SRC, "لأنني الدائن", "ar", "zh")[1] == 2.0,
      str(LOC.ratio_ok(SRC, "\u200fلأنني الدائن\u200f", "ar", "zh")))

print("\n[lang] 5 书写方向与文本规范化")

for code in ("ar", "he", "ur", "fa"):
    check(f"{code} 判为 RTL", L.is_rtl(code) is True)
for code in ("en", "zh", "ja", "tr"):
    check(f"{code} 判为 LTR", L.is_rtl(code) is False)
check("target_direction 返回 rtl", L.target_direction("ar") == "rtl")
check("target_direction 返回 ltr", L.target_direction("en") == "ltr")
check("规范化删掉不可见控制符",
      L.normalize_target_text("\u200fمرحبا\u200e") == "مرحبا")
check("规范化压平多余空白",
      L.normalize_target_text("  a \n b  ") == "a b")
check("规范化不动阿语变音符",
      L.normalize_target_text("مُحَمَّد") == "مُحَمَّد")

# ================================================================ 6 译文来源
print("\n[lang] 6 译文来源：默认 fail-closed，可选模型补译")


def set_pair(src: str, tgt: str) -> None:
    C.LANG["source"], C.LANG["target"] = src, tgt


def reset() -> None:
    set_pair("zh", "ar")
    C.LINES["translation"]["mode"] = "supplied"
    C.LINES["trans_file"].unlink(missing_ok=True)
    C.LINES["trans_supp_file"].unlink(missing_ok=True)
    (C.WORK / "04_trans_model.tsv").unlink(missing_ok=True)
    os.environ.pop("DUB_TRANSLATE_API_KEY", None)


reset()
cards = {
    "cards": [
        {"id": "C001", "start": 0.0, "end": 1.5, "dur": 1.5, "text": "因为我是债主"},
        {"id": "C002", "start": 1.6, "end": 3.0, "dur": 1.4, "text": "你为什么找我妈要200万"},
    ],
    "stats": {"count": 2, "total_text_chars": 20, "total_speech_sec": 2.9, "avg_dur": 1.45},
}
C.F_CARDS.parent.mkdir(parents=True, exist_ok=True)
C.F_CARDS.write_text(json.dumps(cards, ensure_ascii=False), encoding="utf-8")

rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("默认 mode=supplied 缺译时退出码 1", rc == 1, f"rc={rc}")
check("缺译句 trans_source=missing",
      all(l["trans_source"] == "missing" for l in lines if l["dubtable"]))
check("缺译句译文为空，没有拿原文冒充",
      all(l["ar"] == "" and l["zh"] for l in lines))
check("每句带上语言对与方向",
      all(l["src_lang"] == "zh" and l["tgt_lang"] == "ar" and l["dir"] == "rtl"
          for l in lines))

C.LINES["trans_file"].write_text(
    "C001\tلأنني الدائن\nC002\tلماذا تطلب من أمي مليونين؟\n", encoding="utf-8")
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("补齐译稿后退出码 0", rc == 0, f"rc={rc}")
check("译稿来源标记为 supplied",
      all(l["trans_source"] == "supplied" for l in lines if l["dubtable"]))
check("全部就绪", all(l["ready"] for l in lines))

C.LINES["trans_supp_file"].write_text("C001\tلأنني صاحب الدين\n", encoding="utf-8")
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("补译稿覆盖主译稿", any(l["trans_source"] == "supplied_supp" for l in lines))
check("覆盖后的译文进了结果",
      any(l["ar"] == "لأنني صاحب الدين" for l in lines))
C.LINES["trans_supp_file"].unlink()

# 模型模式但没 key：必须报配置错误，且不产出任何译文
reset()
C.LINES["translation"]["mode"] = "model"
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("model 模式缺 key 时退出码 2", rc == 2, f"rc={rc}")
check("缺 key 时仍然没有译文（不凭空生成）",
      all(l["ar"] == "" for l in lines if l["dubtable"]))
check("缺 key 时 trans_source 仍是 missing",
      all(l["trans_source"] == "missing" for l in lines if l["dubtable"]))
check("缺 key 不写模型缓存", not (C.WORK / "04_trans_model.tsv").exists())

# 模型模式 + key：用替身代替网络调用
os.environ["DUB_TRANSLATE_API_KEY"] = "test-key"
calls: list[list[tuple[str, str]]] = []


def fake_translate(pairs, src, tgt):
    calls.append(list(pairs))
    return {cid: f"[{tgt}]{text}" for cid, text in pairs}


LOC._model_translate = fake_translate
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("model 模式有 key 时退出码 0", rc == 0, f"rc={rc}")
check("模型补译的句子标记为 model",
      all(l["trans_source"] == "model" for l in lines if l["dubtable"]))
check("模型补译结果进了译文", all(l["ar"].startswith("[ar]") for l in lines))
check("模型补译写缓存", (C.WORK / "04_trans_model.tsv").exists())
check("接口按 batch 调用一次", len(calls) == 1, str(len(calls)))

calls.clear()
rc = LOC.main()
check("重跑读缓存，不再调用接口", len(calls) == 0, str(len(calls)))
check("重跑仍然退出码 0", rc == 0, f"rc={rc}")

# 模型只回一半：剩下的仍然算缺译，不补空字符串
reset()
C.LINES["translation"]["mode"] = "model"
os.environ["DUB_TRANSLATE_API_KEY"] = "test-key"
(C.WORK / "04_trans_model.tsv").unlink(missing_ok=True)
LOC._model_translate = lambda pairs, s, t: {pairs[0][0]: "ترجمة"}
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("模型只回一部分时仍判缺译（退出码 1）", rc == 1, f"rc={rc}")
check("模型没回的句子没有译文",
      sum(1 for l in lines if l["dubtable"] and not l["ar"]) == 1)

# 未知 mode：不能悄悄按 supplied 跑
reset()
C.LINES["translation"]["mode"] = "google"
rc = LOC.main()
check("未知 translation.mode 报错", rc == 2, f"rc={rc}")

# zh→en 走一遍完整 S4：英文边界生效
reset()
set_pair("zh", "en")
(C.WORK / "04_trans_model.tsv").unlink(missing_ok=True)
C.LINES["trans_file"].write_text(
    "C001\tBecause I am the creditor\n"
    "C002\tWhy did you ask my mother for two million?\n", encoding="utf-8")
rc = LOC.main()
lines = json.loads(C.F_LINES.read_text())
check("zh→en 合规英文译文通过", rc == 0, f"rc={rc}")
check("zh→en 的行标了 en/ltr",
      all(l["tgt_lang"] == "en" and l["dir"] == "ltr" for l in lines))

# 同一份英文译文，按 ar 边界重判会被拒（证明闸门跟着目标语言走）
reset()
C.LINES["ratio_min"], C.LINES["ratio_max"] = 1.0, 3.2
rc = LOC.main()
check("同一译文按 ar 边界被判异常（退出码 1）", rc == 1, f"rc={rc}")
C.LINES["ratio_min"] = C.LINES["ratio_max"] = None
reset()

# ================================================================ 7 质检身份
print("\n[lang] 7 质检报告 identity 记录语言对与推理设备")

ident = G.build_identity({"source_sha256": "a" * 64})
check("identity 带 languages 块", isinstance(ident.get("languages"), dict))
check("identity 记下语言对", ident["languages"]["source"] == "zh"
      and ident["languages"]["target"] == "ar")
check("identity 记下 OCR 语言包", ident["languages"]["ocr_lang"] == "chi_sim")
check("identity 记下音色", ident["languages"]["voice"] == "ar-SA-HamedNeural")
check("identity 记下长度比与依据（zh→ar 来自语言对表）",
      ident["languages"]["ratio_bounds"] == [1.0, 3.2]
      and ident["languages"]["ratio_basis"] == "pair")
C.LINES["ratio_min"], C.LINES["ratio_max"] = 0.4, 1.6
ident_cfg = G.build_identity({"source_sha256": "a" * 64})
check("显式覆盖时 identity 的依据写 config",
      ident_cfg["languages"]["ratio_basis"] == "config"
      and ident_cfg["languages"]["ratio_bounds"] == [0.4, 1.6],
      str(ident_cfg["languages"]))
C.LINES["ratio_min"] = C.LINES["ratio_max"] = None
check("identity 带 runtime 块", isinstance(ident.get("runtime"), dict))
check("没有 S6 产物时 provider 记为 unavailable",
      ident["runtime"]["provider_used"] == "unavailable", str(ident["runtime"]))
check("identity 记 onnxruntime 版本", "onnxruntime" in ident["versions"])

C.F_STEM.mkdir(parents=True, exist_ok=True)
(C.F_STEM / "stats.json").write_text(json.dumps({
    "voc_ratio": 0.42,
    "provider": {
        "mode": "auto", "selected": [CUDA, CPU], "actual": [CPU],
        "provider_used": CPU, "fell_back": True, "accelerated": False,
        "available": [CUDA, CPU], "note": "请求 CUDA，实际会话使用 CPU",
    },
}), encoding="utf-8")
ident = G.build_identity({"source_sha256": "a" * 64})
check("identity 抄下 S6 实际用的 provider", ident["runtime"]["provider_used"] == CPU)
check("identity 记下是否回退", ident["runtime"]["fell_back"] is True)
check("identity 记下可用 provider 列表", ident["runtime"]["available"] == [CUDA, CPU])
check("identity 记下译文来源统计",
      ident["languages"]["translation_sources"].get("supplied", 0) >= 0)
(C.F_STEM / "stats.json").unlink()

# identity 里的语言配置不合法时不能把质检搞崩
reset()
C.LANG["target"] = "xx"
ident = G.build_identity({"source_sha256": "a" * 64})
check("未知目标语言时 identity 仍能生成", isinstance(ident, dict))
check("未知目标语言在 identity 里标为 unresolved",
      str(ident["languages"]["voice"]).startswith("unresolved"),
      str(ident["languages"]["voice"]))
reset()

print(f"\n[lang] 通过 {ok} / 失败 {fail}")
sys.exit(0 if fail == 0 else 1)
