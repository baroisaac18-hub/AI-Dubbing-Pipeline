"""languages.py — 语言对（源语言 → 目标语言）的唯一解析层。

S2 的 OCR 语言包、S4 的长度比闸门、S5 的音色都从这里按语言对推导，
不再散落在各阶段的硬编码里。默认对是 zh → ar，与改造前逐字节一致。

约定：
  - 语言代码用 BCP-47 的主子标签（zh / ar / en …），大小写与 `-` `_` 不敏感。
  - 表里没有的语言**不猜**：抛 LanguageConfigError，并写明该在 config 的哪个键上
    显式覆盖。猜一个错的边界或音色，比明确报错代价大得多——错边界会悄悄放行
    不合格译文，错音色会合成出另一种语言的声音。

本次改动里唯一"实测过"的语言是 ar（长度比边界来自历史作业）。其他条目是
按脚本密度给的**启发式初值**，用之前应当在自己的素材上校准，见 ratio_basis()。
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- 错误
class LanguageConfigError(ValueError):
    """语言对/语言代码的配置问题：无法从表里推导，需要人去 config 里写明。"""


class LanguagePackError(RuntimeError):
    """tesseract 语言包缺失。缺包时 tesseract 返回空文本而不是报错，必须提前拦。"""


# ---------------------------------------------------------------- 代码规范化
_ZH_VARIANTS = {
    "zh-hant": "zh-hant", "zh-tw": "zh-hant", "zh-hk": "zh-hant", "zh-mo": "zh-hant",
    "zh-hans": "zh", "zh-cn": "zh", "zh-sg": "zh",
}
_ALIASES = {
    "fil": "tl", "nb": "no", "nn": "no", "iw": "he", "in": "id", "ji": "yi",
    "cmn": "zh", "arb": "ar", "msa": "ms", "zsm": "ms", "pes": "fa", "prs": "fa",
}


def norm_code(code: str) -> str:
    """把 BCP-47 变体收敛成表里用的主键（zh-CN → zh，zh-TW → zh-hant，fil → tl）。"""
    c = (code or "").strip().lower().replace("_", "-")
    if not c:
        raise LanguageConfigError("语言代码为空：检查 config.LANG['source'] / ['target']")
    if c in _ZH_VARIANTS:
        return _ZH_VARIANTS[c]
    if c.startswith("zh"):
        return "zh-hant" if ("hant" in c or c.split("-")[-1] in {"tw", "hk", "mo"}) else "zh"
    base = c.split("-")[0]
    return _ALIASES.get(base, base)


def pair_label(source: str, target: str) -> str:
    return f"{norm_code(source)}→{norm_code(target)}"


# ---------------------------------------------------------------- 书写方向
# 从右到左书写的语言。这里只用于"往哪边排"的判断，不做字形整形（见文档）。
RTL_LANGS = frozenset({
    "ar", "arc", "ckb", "dv", "fa", "he", "khw", "ks", "ku", "nqo",
    "ps", "sd", "ug", "ur", "yi",
})


def is_rtl(code: str) -> bool:
    return norm_code(code) in RTL_LANGS


def target_direction(code: str) -> str:
    return "rtl" if is_rtl(code) else "ltr"


# 词之间不用空格分词的语言：OCR 结果拼接时不能插空格，否则会把一句话拆散。
NO_SPACE_LANGS = frozenset({"zh", "zh-hant", "ja", "th", "lo", "my", "km"})


def space_delimited(code: str) -> bool:
    return norm_code(code) not in NO_SPACE_LANGS


def token_joiner(code: str) -> str:
    """OCR 词块拼接符：空格分词的语言用空格，中日泰一类直接相连。"""
    return " " if space_delimited(code) else ""


# ---------------------------------------------------------------- OCR：tesseract 语言包
TESSERACT_LANGS = {
    "zh": "chi_sim", "zh-hant": "chi_tra",
    "ar": "ara", "en": "eng", "fr": "fra", "de": "deu", "es": "spa", "pt": "por",
    "it": "ita", "nl": "nld", "ru": "rus", "uk": "ukr", "pl": "pol", "cs": "ces",
    "sk": "slk", "ro": "ron", "hu": "hun", "bg": "bul", "hr": "hrv", "sr": "srp",
    "el": "ell", "tr": "tur", "he": "heb", "fa": "fas", "ur": "urd", "hi": "hin",
    "bn": "ben", "ta": "tam", "te": "tel", "ne": "nep", "si": "sin",
    "ja": "jpn", "ko": "kor", "th": "tha", "vi": "vie", "id": "ind", "ms": "msa",
    "tl": "tgl", "km": "khm", "lo": "lao", "my": "mya", "am": "amh", "sw": "swa",
    "af": "afr", "ka": "kat", "kk": "kaz", "uz": "uzb", "az": "aze", "hy": "hye",
    "ca": "cat", "eu": "eus", "gl": "glg", "sv": "swe", "da": "dan", "fi": "fin",
    "no": "nor",
}


def tesseract_lang(code: str) -> str:
    key = norm_code(code)
    if key not in TESSERACT_LANGS:
        raise LanguageConfigError(
            f"未收录的源语言 {key!r}：不知道它对应哪个 tesseract 语言包。\n"
            f"  在 config.OCR['lang'] 里直接写包名（如 'chi_sim'、'ara'、'eng+ara'），\n"
            f"  已收录: {', '.join(sorted(TESSERACT_LANGS))}"
        )
    return TESSERACT_LANGS[key]


def resolve_ocr_lang(source: str, explicit: str | None = None) -> str:
    """显式覆盖优先，否则按源语言查表。"""
    if explicit:
        return str(explicit).strip()
    return tesseract_lang(source)


def check_lang_pack(lang: str, installed) -> None:
    """语言包不在已安装列表里就抛 LanguagePackError（带安装命令）。

    tesseract 缺包时返回空字符串而不报错，整条流水线会跑出"没有台词"的成品。
    宁可在抽帧前停下。
    """
    have = {str(x) for x in (installed or [])}
    parts = [p.strip() for p in str(lang).split("+") if p.strip()]
    missing = [p for p in parts if p not in have]
    if not missing:
        return
    pkgs = " ".join(f"tesseract-ocr-{p.replace('_', '-')}" for p in missing)
    raise LanguagePackError(
        f"tesseract 缺少语言包: {', '.join(missing)}\n"
        f"  Debian/Ubuntu: apt install {pkgs}\n"
        f"  macOS: brew install tesseract-lang\n"
        f"  已安装: {', '.join(sorted(have)) or '(查询不到)'}\n"
        f"  （缺包时 tesseract 不报错、只返回空文本，所以在抽帧前拦下）"
    )


# ---------------------------------------------------------------- TTS：edge-tts 音色
# 每种目标语言一个默认音色。**这是快照，不是实时查询**：edge-tts 的音色表会变，
# 用 `edge-tts --list-voices` 核对，或在 config.TTS['voice'] 里显式覆盖。
# 只有 ar 的取值是历史作业里用过的；其余是各 locale 的常规默认，未在本次改动中逐个试听。
EDGE_VOICES = {
    "ar": "ar-SA-HamedNeural",
    "zh": "zh-CN-YunxiNeural", "zh-hant": "zh-TW-YunJheNeural",
    "en": "en-US-GuyNeural", "es": "es-ES-AlvaroNeural", "fr": "fr-FR-HenriNeural",
    "de": "de-DE-ConradNeural", "it": "it-IT-DiegoNeural", "pt": "pt-BR-AntonioNeural",
    "ru": "ru-RU-DmitryNeural", "tr": "tr-TR-AhmetNeural", "nl": "nl-NL-MaartenNeural",
    "pl": "pl-PL-MarekNeural", "uk": "uk-UA-OstapNeural", "cs": "cs-CZ-AntoninNeural",
    "sk": "sk-SK-LukasNeural", "ro": "ro-RO-EmilNeural", "hu": "hu-HU-TamasNeural",
    "bg": "bg-BG-BorislavNeural", "hr": "hr-HR-SreckoNeural", "sr": "sr-RS-NicholasNeural",
    "el": "el-GR-NestorasNeural", "sv": "sv-SE-MattiasNeural", "da": "da-DK-JeppeNeural",
    "fi": "fi-FI-HarriNeural", "no": "nb-NO-FinnNeural",
    "ja": "ja-JP-KeitaNeural", "ko": "ko-KR-InJoonNeural", "th": "th-TH-NiwatNeural",
    "vi": "vi-VN-NamMinhNeural", "id": "id-ID-ArdiNeural", "ms": "ms-MY-OsmanNeural",
    "tl": "fil-PH-AngeloNeural", "hi": "hi-IN-MadhurNeural", "bn": "bn-BD-PradeepNeural",
    "ta": "ta-IN-ValluvarNeural", "te": "te-IN-MohanNeural", "ne": "ne-NP-SagarNeural",
    "si": "si-LK-SameeraNeural", "km": "km-KH-PisethNeural", "lo": "lo-LA-ChanthavongNeural",
    "my": "my-MM-ThihaNeural", "am": "am-ET-AmehaNeural", "sw": "sw-KE-RafikiNeural",
    "af": "af-ZA-WillemNeural", "ka": "ka-GE-GiorgiNeural", "kk": "kk-KZ-DauletNeural",
    "uz": "uz-UZ-SardorNeural", "az": "az-AZ-BabekNeural", "hy": "hy-AM-HaykNeural",
    "he": "he-IL-AvriNeural", "fa": "fa-IR-FaridNeural", "ur": "ur-PK-AsadNeural",
    "ca": "ca-ES-EnricNeural",
}

_VOICE_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-\w+Neural$")


def default_voice(target: str) -> str:
    key = norm_code(target)
    if key not in EDGE_VOICES:
        raise LanguageConfigError(
            f"未收录的目标语言 {key!r}：不知道用哪个 edge-tts 音色。\n"
            f"  在 config.TTS['voice'] 里直接写音色名（`edge-tts --list-voices` 可列出），\n"
            f"  已收录: {', '.join(sorted(EDGE_VOICES))}"
        )
    return EDGE_VOICES[key]


def resolve_voice(target: str, explicit: str | None = None) -> str:
    voice = str(explicit).strip() if explicit else default_voice(target)
    if not _VOICE_RE.match(voice):
        raise LanguageConfigError(
            f"音色名 {voice!r} 不像 edge-tts 的音色（形如 ar-SA-HamedNeural）。\n"
            f"  用 `edge-tts --list-voices` 查准确名字，写进 config.TTS['voice']。"
        )
    return voice


# ---------------------------------------------------------------- 长度比边界
# 长度比 = len(译文) / len(源文)，都是字符数（含空格，与改造前同一把尺子）。
#
# 查表分两级：
#   1. RATIO_PAIRS 按（源语言, 目标语言）查——源文是汉语时，译文长度主要取决于
#      目标语言；源文不是汉语时，长度差是**两种语言共同**决定的，只按目标语言查
#      会错得很离谱（en→ar 的比值约 0.4~1.0，用 ar 的 1.0~3.2 会把合格句全判异常）。
#   2. 该对没收录时退回 RATIO_BOUNDS（按目标语言），它假设源语言是汉语。
#      报告的 ratio_basis 会写 "target"，提醒你这条不是按语言对给的。
#
# RATIO_PAIRS 里 ("zh","ar") 是 67 句真实作业的校准值，("en","ar") 来自实测；
# 其余是按字符密度估的**启发式初值**，只保证量级不荒唐，不保证在你的素材上不误杀。
# 第一次换语言时，先跑一遍看 04_lines.json 里 ratio 的分布再定。
RATIO_BOUNDS = {
    "ar": (1.0, 3.2),
    "he": (0.9, 3.0),
    "fa": (1.0, 3.3),
    "ur": (1.0, 3.4),
    "en": (1.5, 6.0),
    "es": (1.6, 6.5), "fr": (1.7, 7.0), "de": (1.7, 7.5), "it": (1.6, 6.5),
    "pt": (1.6, 6.5), "nl": (1.6, 7.0), "ca": (1.6, 6.5),
    "ru": (1.5, 6.5), "uk": (1.5, 6.5), "pl": (1.4, 6.0), "cs": (1.4, 6.0),
    "sk": (1.4, 6.0), "ro": (1.5, 6.5), "hu": (1.4, 6.5), "bg": (1.5, 6.5),
    "hr": (1.4, 6.0), "sr": (1.4, 6.0), "el": (1.5, 6.5), "tr": (1.3, 5.5),
    "ja": (0.7, 2.2), "ko": (0.9, 3.0), "zh": (0.8, 2.0), "zh-hant": (0.8, 2.0),
    "th": (1.2, 4.5), "vi": (1.5, 5.5), "id": (1.4, 5.5), "ms": (1.4, 5.5),
    "tl": (1.5, 6.0), "hi": (1.3, 4.5), "bn": (1.3, 4.8), "ta": (1.6, 6.0),
    "te": (1.6, 6.0), "ne": (1.3, 4.8), "si": (1.6, 6.0), "km": (1.2, 4.5),
    "lo": (1.2, 4.5), "my": (1.2, 4.5), "am": (1.2, 4.0), "sw": (1.5, 6.0),
    "af": (1.5, 6.0), "ka": (1.5, 6.0), "kk": (1.5, 6.0), "uz": (1.4, 5.5),
    "az": (1.4, 5.5), "hy": (1.5, 6.0), "sv": (1.5, 6.5), "da": (1.5, 6.5),
    "fi": (1.5, 7.0), "no": (1.5, 6.5),
}

# 按（源, 目标）查。键用 norm_code 之后的主键，插入顺序不影响结果。
RATIO_PAIRS = {
    # 汉语源：译文长度主要由目标语言决定，与目标语言表基本一致，但写成对更明确
    ("zh", "ar"): (1.0, 3.2),        # 实测：67 句历史作业
    ("zh", "en"): (2.0, 5.5),
    ("zh", "ja"): (0.7, 2.2),
    ("zh", "ko"): (0.9, 3.0),
    ("zh", "he"): (0.9, 3.0),
    # 英语源：译文比源文短（阿语/汉语都比英语字符密度高）
    ("en", "ar"): (0.4, 1.0),        # 实测
    ("en", "zh"): (0.15, 0.5),
    ("en", "ja"): (0.5, 1.4),
    ("en", "ko"): (0.4, 1.2),
    ("en", "he"): (0.4, 1.0),
    ("en", "fa"): (0.4, 1.0),
    ("en", "ur"): (0.4, 1.0),
    ("en", "es"): (0.85, 1.3),
    ("en", "fr"): (0.85, 1.35),
    ("en", "de"): (0.8, 1.35),
    ("en", "it"): (0.85, 1.3),
    ("en", "pt"): (0.85, 1.3),
    ("en", "ru"): (0.6, 1.3),
    ("en", "tr"): (0.6, 1.2),
    # 其他常见组合
    ("ja", "ar"): (1.0, 2.4),
    ("ja", "zh"): (0.6, 1.2),
    ("ja", "en"): (1.6, 4.5),
    ("ko", "ar"): (0.9, 2.2),
    ("ko", "zh"): (0.5, 1.2),
    ("ar", "en"): (1.1, 2.6),
    ("ar", "zh"): (0.25, 0.8),
    ("es", "fr"): (0.8, 1.25),
    ("es", "en"): (0.75, 1.25),
    ("es", "ar"): (0.4, 1.0),
    ("fr", "es"): (0.8, 1.25),
    ("fr", "en"): (0.75, 1.3),
    ("fr", "ar"): (0.4, 1.0),
    ("de", "en"): (0.7, 1.25),
    ("de", "ar"): (0.4, 1.0),
    ("pt", "es"): (0.85, 1.2),
    ("ru", "en"): (0.6, 1.4),
    ("ru", "ar"): (0.35, 1.0),
    ("tr", "ar"): (0.4, 1.0),
    ("hi", "ar"): (0.6, 1.6),
    ("vi", "en"): (0.8, 1.4),
    ("id", "en"): (0.85, 1.35),
}

# 有实测支撑的语言对（其余为启发式初值）
RATIO_PAIRS_MEASURED = frozenset({("zh", "ar"), ("en", "ar")})


def pair_key(source: str, target: str) -> tuple[str, str]:
    return norm_code(source), norm_code(target)


def pair_ratio_bounds(source: str, target: str) -> tuple[float, float] | None:
    """该语言对的边界；未收录返回 None（交给目标语言表兜底）。"""
    return RATIO_PAIRS.get(pair_key(source, target))


def ratio_bounds(target: str) -> tuple[float, float]:
    """只按目标语言查（假设源语言是汉语）。"""
    key = norm_code(target)
    if key not in RATIO_BOUNDS:
        raise LanguageConfigError(
            f"未收录的目标语言 {key!r}：没有可信的长度比边界，不能凭空给一个。\n"
            f"  在 config.LINES 里同时写 ratio_min 与 ratio_max（字符数比 = 译文字符/源文字符），\n"
            f"  已收录: {', '.join(sorted(RATIO_BOUNDS))}"
        )
    return RATIO_BOUNDS[key]


def ratio_basis(source: str, target: str, explicit_min=None, explicit_max=None) -> str:
    """边界是从哪一级来的：config（配置写死）/ pair（语言对表）/ target（目标语言表）。

    显式覆盖必须报 config，否则报告会把一个人拍的数说成表里的值。
    """
    if explicit_min is not None and explicit_max is not None:
        return "config"
    if pair_ratio_bounds(source, target) is not None:
        return "pair"
    if norm_code(target) in RATIO_BOUNDS:
        return "target"
    raise LanguageConfigError(
        f"没有 ({norm_code(source)}, {norm_code(target)}) 这一对的长度比边界，"
        f"目标语言 {norm_code(target)!r} 也没有兜底值"
    )


def resolve_ratio_bounds(source: str, target: str,
                         explicit_min=None, explicit_max=None) -> tuple[float, float]:
    """显式 min/max > 语言对表 > 目标语言表。只给一个 min/max 视为配置错误。"""
    has_min, has_max = explicit_min is not None, explicit_max is not None
    if has_min != has_max:
        raise LanguageConfigError(
            "config.LINES 的 ratio_min / ratio_max 必须成对覆盖："
            f"现在 ratio_min={explicit_min!r}、ratio_max={explicit_max!r}"
        )
    if has_min and has_max:
        lo, hi = float(explicit_min), float(explicit_max)
        if lo <= 0 or hi <= 0 or lo > hi:
            raise LanguageConfigError(
                f"ratio 边界不合法: [{lo}, {hi}]（要求 0 < min <= max）"
            )
        return lo, hi
    pair = pair_ratio_bounds(source, target)
    if pair is not None:
        return pair
    try:
        return ratio_bounds(target)
    except LanguageConfigError as e:
        raise LanguageConfigError(
            f"没有 ({norm_code(source)}, {norm_code(target)}) 这一对的长度比边界。\n"
            f"  在 config.LINES 里同时写 ratio_min 与 ratio_max（字符数比 = 译文字符/源文字符）。\n"
            f"  已收录的语言对: {', '.join(f'{a}->{b}' for a, b in sorted(RATIO_PAIRS))}"
        ) from e


# ---------------------------------------------------------------- 文本规范化
# 双向控制符在 JSON/TSV 里看不见，却会让 len() 多算字符、让 TTS 多出停顿。
# 只删这些不可见控制符，不动任何可见字符（阿拉伯语的变音符、连写控制符保留）。
_BIDI_CTRL = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def normalize_target_text(text: str) -> str:
    t = _BIDI_CTRL.sub("", text or "")
    return re.sub(r"\s+", " ", t).strip()
