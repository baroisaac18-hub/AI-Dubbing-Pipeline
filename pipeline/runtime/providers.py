"""providers.py — onnxruntime 执行提供者（EP）的选择与记录。

目标：有 GPU 就用，没 GPU 就用 CPU，且**跑完能说出实际用了哪个**。

规则：
  1. 自动模式（默认，config.SEPARATE['providers'] 为空）：按 CUDA → DirectML →
     CoreML → CPU 的顺序，取第一个 onnxruntime 报告可用的加速器，并在末尾挂上
     CPU 作为兜底。一个加速器都没有时就是纯 CPU，不报错、不改行为。
  2. 显式覆盖：config 里写了名字就按写的来。写了但当前 onnxruntime 不提供 →
     **报错**，不静默降级。显式点名 CUDA 却悄悄跑在 CPU 上，是最难发现的一类
     "以为加速了其实没有"。
  3. 以会话实际加载的 provider 为准：`InferenceSession.get_providers()` 才是
     真相。请求了 CUDA 但系统缺 CUDA 库时 onnxruntime 会打印警告并退回 CPU，
     这时 requested 与 actual 不一致，记录里要看得出这一点。

不在这里 import onnxruntime：S9 质检和离线测试都不需要它。
"""
from __future__ import annotations

CPU = "CPUExecutionProvider"

# 自动模式的偏好顺序。DirectML 在 Windows，CoreML 在 macOS，CUDA 在 Linux/Windows。
PREFERENCE = (
    "CUDAExecutionProvider",
    "DmlExecutionProvider",
    "CoreMLExecutionProvider",
    CPU,
)

_ALIASES = {
    "cuda": "CUDAExecutionProvider",
    "cudaexecutionprovider": "CUDAExecutionProvider",
    "dml": "DmlExecutionProvider",
    "directml": "DmlExecutionProvider",
    "dmlexecutionprovider": "DmlExecutionProvider",
    "coreml": "CoreMLExecutionProvider",
    "coremlexecutionprovider": "CoreMLExecutionProvider",
    "cpu": CPU,
    "cpuexecutionprovider": CPU,
    "tensorrt": "TensorrtExecutionProvider",
    "rocm": "ROCMExecutionProvider",
    "migraphx": "MIGraphXExecutionProvider",
    "openvino": "OpenVINOExecutionProvider",
    "qnn": "QNNExecutionProvider",
}

_KNOWN = PREFERENCE + tuple(_ALIASES.values())


class ProviderConfigError(ValueError):
    """config.SEPARATE['providers'] 写了不可用的 provider。"""


def available_providers() -> list[str]:
    """onnxruntime 报告的可用 EP。装不上 onnxruntime 时返回空表（由调用方先报缺依赖）。"""
    try:
        import onnxruntime as ort
    except ImportError:
        return []
    try:
        return list(ort.get_available_providers())
    except Exception:  # noqa: BLE001  —— 某些打包版本会在这里抛
        return []


def canonical(name: str, known=()) -> str:
    key = str(name or "").strip()
    if not key:
        raise ProviderConfigError("config.SEPARATE['providers'] 里有空项")
    low = key.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    for p in list(known) + list(_KNOWN):
        if p.lower() == low:
            return p
    raise ProviderConfigError(
        f"未知的 provider {key!r}。可用别名: {', '.join(sorted(_ALIASES))}\n"
        f"  当前 onnxruntime 提供: {', '.join(known) or '(查询不到)'}"
    )


def _is_auto(request) -> bool:
    if request is None:
        return True
    if isinstance(request, str):
        return request.strip().lower() in {"", "auto"}
    if isinstance(request, (list, tuple)):
        return len(request) == 0
    raise ProviderConfigError(
        f"config.SEPARATE['providers'] 应是列表或 'auto'，实际是 {type(request).__name__}"
    )


def select(request=None, available=None) -> dict:
    """算出要传给 InferenceSession 的 providers 列表，并给出决策记录。

    返回 dict：mode / requested / available / selected / accelerated / note
    """
    avail = list(available_providers() if available is None else available)

    if _is_auto(request):
        accel = [p for p in PREFERENCE if p != CPU and p in avail]
        selected = accel[:1]
        if CPU in avail or not avail:
            selected = selected + [CPU]
        if accel:
            note = f"自动：可用加速器 {accel[0]}"
        else:
            note = "自动：未发现 GPU 加速器，按 CPU 运行（与无 GPU 环境行为一致）"
        return {
            "mode": "auto",
            "requested": [],
            "available": avail,
            "selected": selected,
            "accelerated": any(p != CPU for p in selected),
            "note": note,
        }

    req = [request] if isinstance(request, str) else list(request)
    names = [canonical(x, avail) for x in req]
    missing = [n for n in names if n not in avail]
    if missing:
        raise ProviderConfigError(
            f"config.SEPARATE['providers'] 指定了 {missing}，但当前 onnxruntime 只提供 "
            f"{avail or '(无)'}。\n"
            f"  要么装对应版本（如 pip install onnxruntime-gpu 才有 CUDAExecutionProvider），\n"
            f"  要么把它从配置里去掉（去掉即自动选择）。"
        )
    selected = names if CPU in names else names + [CPU]
    return {
        "mode": "config",
        "requested": names,
        "available": avail,
        "selected": selected,
        "accelerated": any(p != CPU for p in selected),
        "note": f"配置指定：{names[0]}" + ("" if CPU in names else "，末尾自动补 CPU 兜底"),
    }


def record_actual(plan: dict, actual) -> dict:
    """把会话实际加载的 provider 并进记录。actual 来自 sess.get_providers()。"""
    rec = dict(plan)
    act = [str(p) for p in (actual or [])]
    rec["actual"] = act
    used = act[0] if act else (plan["selected"][0] if plan.get("selected") else "unknown")
    rec["provider_used"] = used
    rec["fell_back"] = bool(plan.get("selected") and act and act[0] != plan["selected"][0])
    if rec["fell_back"]:
        extra = f"请求 {plan['selected'][0]}，实际会话使用 {act[0]}（多半是缺对应运行库）"
        rec["note"] = f"{plan.get('note', '')}；{extra}" if plan.get("note") else extra
    rec["accelerated"] = used != CPU
    return rec
