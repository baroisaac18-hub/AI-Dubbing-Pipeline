"""s4_lines.py — 断句 + 译语回填 + 长度比校验（语言对可配置，默认 zh→ar）。

输入：03_cards.json + 译文表 04_trans.tsv（列：card_id<TAB>译文）
输出：04_lines.json：每句含 id / 时间窗 / 源文 / 译文 / 是否可配音 / 问题标记

判定规则（阈值集中在 config.LINES，语言相关的边界由 LANG['target'] 推导）：
  is_dubtable = 源文长度 >= dubtable_min_zh 且 未命中 skip_patterns
  长度比 = len(译文) / len(源文)，落在该目标语言的 [min, max] 内视为合理

译文来源逐句记录在 trans_source 里，报告能看清哪句是谁给的：
  supplied       主译稿 04_trans.tsv
  supplied_supp  补译稿 04_trans_supp.tsv（覆盖主译稿同 ID）
  model          配置了 key 时由模型补译（缓存 04_trans_model.tsv，重跑不重复计费）
  missing        缺译。缺译一律阻塞，绝不拿原文冒充译文。
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

import config as C
from pipeline.runtime import languages as L

SRC_MISSING = "missing"


class TranslationConfigError(RuntimeError):
    """translation.mode=model 但缺 key / 接口不可用：配置问题，不是缺译。"""


# ---------------------------------------------------------------- 语言对
def source_lang() -> str:
    return L.norm_code(C.LANG["source"])


def target_lang() -> str:
    return L.norm_code(C.LANG["target"])


def bounds(source: str | None = None, target: str | None = None) -> tuple[float, float]:
    return L.resolve_ratio_bounds(
        source or C.LANG["source"], target or C.LANG["target"],
        C.LINES["ratio_min"], C.LINES["ratio_max"],
    )


def normalize(text: str) -> str:
    return L.normalize_target_text(text)


# ---------------------------------------------------------------- 译稿
def load_trans(path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        out[parts[0].strip()] = parts[1].strip()
    return out


def is_dubtable(src: str) -> bool:
    if len(src) < C.LINES["dubtable_min_zh"]:
        return False
    return not any(re.search(p, src) for p in C.LINES["skip_patterns"])


def ratio_ok(src: str, tgt: str, target: str | None = None,
             source: str | None = None) -> tuple[bool, float]:
    """长度比是否落在该（源, 目标）语言对的区间内。

    target / source 省略时用 config 里的语言对。边界按语言对查，没有该对时
    退回目标语言表（假设源文是汉语），见 pipeline/runtime/languages.py。
    """
    if not src:
        return False, 0.0
    lo, hi = bounds(source, target)
    r = len(normalize(tgt)) / len(src)
    return (lo <= r <= hi), round(r, 2)


# ---------------------------------------------------------------- 模型补译
_SYSTEM = (
    "You translate dubbing scripts. Translate each value of the given JSON object "
    "from {src} into {tgt}. Requirements: spoken style, one short sentence per line, "
    "keep names, numbers and on-screen meaning; no notes, no explanations, no "
    "transliteration of the source. Return ONLY a JSON object with exactly the same "
    "keys as the input and the translated string as each value."
)


def _model_translate(pairs: list[tuple[str, str]], src: str, tgt: str) -> dict[str, str]:
    """调用兼容 OpenAI /chat/completions 的接口批量翻译。只返回拿到的键。"""
    cfg = C.LINES["translation"]
    key = os.environ.get(cfg["api_key_env"], "").strip()
    if not key:
        raise TranslationConfigError(
            f"translation.mode=model 但环境变量 {cfg['api_key_env']} 没有设置。\n"
            f"  要么导出 key，要么把 mode 改回 supplied 并自己提供 work/04_trans.tsv。"
        )
    body = {
        "model": cfg["model"],
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _SYSTEM.format(src=src, tgt=tgt)},
            {"role": "user", "content": json.dumps(dict(pairs), ensure_ascii=False)},
        ],
    }
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg["timeout_sec"]) as r:
            payload = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise TranslationConfigError(f"翻译接口返回 HTTP {e.code}: {detail}") from e
    except Exception as e:  # noqa: BLE001  网络/解析问题都归为接口不可用
        raise TranslationConfigError(f"翻译接口不可用: {str(e)[:200]}") from e

    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise TranslationConfigError("翻译接口返回里没有 choices[0].message.content") from e

    text = content.strip()
    if text.startswith("```"):                      # 容忍 ```json 包裹
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise TranslationConfigError(f"翻译接口没有返回 JSON 对象: {text[:120]!r}")
    try:
        obj = json.loads(text[i:j + 1])
    except json.JSONDecodeError as e:
        raise TranslationConfigError(f"翻译结果不是合法 JSON: {text[:120]!r}") from e
    if not isinstance(obj, dict):
        raise TranslationConfigError("翻译结果不是 JSON 对象")
    wanted = {cid for cid, _ in pairs}
    return {
        str(k): str(v).strip()
        for k, v in obj.items()
        if str(k) in wanted and str(v).strip()
    }


def translate_missing(cards: list[dict], src: str, tgt: str) -> dict[str, str]:
    """补译缺译句。先读缓存，再按 batch_size 请求；结果写回缓存。"""
    cfg = C.LINES["translation"]
    cache_path = C.WORK / "04_trans_model.tsv"
    cache = load_trans(cache_path)
    got: dict[str, str] = {}
    todo = []
    for c in cards:
        hit = normalize(cache.get(c["id"], ""))
        if hit:
            got[c["id"]] = hit
        else:
            todo.append((c["id"], c["text"]))

    def flush() -> None:
        merged = dict(cache)
        merged.update(got)
        cache_path.write_text(
            "".join(f"{k}\t{v}\n" for k, v in sorted(merged.items())), encoding="utf-8"
        )

    size = max(1, int(cfg["batch_size"]))
    for i in range(0, len(todo), size):
        batch = todo[i:i + size]
        print(f"[s4] 模型补译 {i + len(batch)}/{len(todo)} 句 → {cfg['model']}")
        got.update(_model_translate(batch, src, tgt))
        # 每批立刻落盘：后面批次失败时，已经付过费的译文不会丢
        flush()
    return got


# ---------------------------------------------------------------- 主流程
def main() -> int:
    if not C.F_CARDS.exists():
        print("缺少 03_cards.json，请先运行 s3_cards.py", file=sys.stderr)
        return 2
    cards = json.loads(C.F_CARDS.read_text())["cards"]

    try:
        src_lang, tgt_lang = source_lang(), target_lang()
        direction = L.target_direction(tgt_lang)
        lo, hi = bounds(src_lang, tgt_lang)
    except L.LanguageConfigError as e:
        print(f"[s4] 语言配置有问题，停止：\n{e}", file=sys.stderr)
        return 2

    trans: dict[str, str] = {}
    prov: dict[str, str] = {}
    for k, v in load_trans(C.LINES["trans_file"]).items():
        trans[k], prov[k] = normalize(v), "supplied"
    for k, v in load_trans(C.LINES["trans_supp_file"]).items():
        trans[k], prov[k] = normalize(v), "supplied_supp"

    dubtable = [c for c in cards if is_dubtable(c["text"])]
    missing = [c for c in dubtable if not trans.get(c["id"])]

    mode = str(C.LINES["translation"].get("mode", "supplied")).lower()
    model_err, model_got = "", {}
    if mode not in {"supplied", "model"}:
        model_err = f"未知的 translation.mode={mode!r}（只支持 supplied / model）"
    elif missing and mode == "model":
        try:
            model_got = translate_missing(missing, src_lang, tgt_lang)
        except TranslationConfigError as e:
            model_err = str(e)
        except Exception as e:  # noqa: BLE001  单次接口故障不该让整轮崩掉
            model_err = f"模型补译失败: {str(e)[:200]}"
        for k, v in model_got.items():
            trans[k], prov[k] = normalize(v), "model"

    lines, issues = [], {"missing": [], "bad_ratio": [], "skipped": []}
    for c in cards:
        src = c["text"]
        tgt = trans.get(c["id"], "")
        dub = is_dubtable(src)
        ok, ratio = (ratio_ok(src, tgt, tgt_lang, src_lang) if tgt else (False, 0.0))

        if not dub:
            issues["skipped"].append(c["id"])
        elif not tgt:
            issues["missing"].append(c["id"])
        elif not ok:
            issues["bad_ratio"].append(f"{c['id']}({ratio})")

        lines.append({
            "id": c["id"],
            "start": c["start"],
            "end": c["end"],
            "dur": c["dur"],
            # 字段名 zh / ar 是历史遗留（契约稳定），含义是"源文 / 译文"
            "zh": src,
            "ar": tgt,
            "src_lang": src_lang,
            "tgt_lang": tgt_lang,
            "dir": direction,
            "trans_source": prov.get(c["id"], SRC_MISSING) if tgt else SRC_MISSING,
            "dubtable": dub,
            "ratio": ratio,
            "ratio_ok": ok,
            "ready": bool(dub and tgt and ok),
        })

    C.F_LINES.write_text(json.dumps(lines, ensure_ascii=False, indent=2))

    ready = sum(1 for l in lines if l["ready"])
    need = len(dubtable)
    by_src: dict[str, int] = {}
    for l in lines:
        if l["dubtable"]:
            by_src[l["trans_source"]] = by_src.get(l["trans_source"], 0) + 1
    print(f"[s4] 语言对 {src_lang}→{tgt_lang} ({direction}) | 长度比 [{lo}, {hi}]"
          f"（{L.ratio_basis(src_lang, tgt_lang, C.LINES['ratio_min'], C.LINES['ratio_max'])}）")
    print(f"[s4] 卡片 {len(lines)} | 需配音 {need} | 就绪 {ready} | "
          f"缺译 {len(issues['missing'])} | 长度比异常 {len(issues['bad_ratio'])}")
    print(f"[s4] 译文来源: " + ", ".join(f"{k}={v}" for k, v in sorted(by_src.items())))
    if issues["missing"]:
        print(f"[s4] 缺译: {','.join(issues['missing'][:12])}")
    if issues["bad_ratio"]:
        print(f"[s4] 异常: {','.join(issues['bad_ratio'][:12])}")
    if model_err:
        print(f"[s4] {model_err}", file=sys.stderr)
        return 2
    return 0 if not issues["missing"] and not issues["bad_ratio"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
