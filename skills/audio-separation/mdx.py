"""s6_separate.py — 伴奏/人声分离（UVR-MDX-NET-Inst_HQ_3，纯 numpy + onnxruntime）。

为什么不用 demucs/torch：
  目标环境无 GPU、内存 ~3.5GB，torch 装不下也跑不动。MDX-Net 的 ONNX 版本用
  numpy 做 STFT → 分块推理 → ISTFT 即可，实测可跑通。

执行设备：有 GPU 就用（CUDA / DirectML / CoreML），没有就 CPU，逻辑在
pipeline/runtime/providers.py。用了哪个 provider 会写进 stats.json 的 provider
字段，S9 再把它抄进质检报告的 identity，这样一份报告能说清"谁跑出来的"。

关键常量由 ONNX 输入维度反推：
  n_fft=7680, hop=1024, dim_f=3072, dim_t=256（改模型必须同步改 config.SEPARATE）

产出：
  work/06_stems/inst.wav  伴奏（保留，S7 用）
  work/06_stems/voc.wav   人声（仅用于核对，不进成片）
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import config as C
from pipeline.runtime import providers as P


def load_model():
    """建推理会话，返回 (session, provider 记录)。

    自动模式：CUDA → DirectML → CoreML → CPU 取第一个可用的，CPU 兜底；
    没有 GPU 时与改造前完全一致（纯 CPU，不报错）。
    配置里显式点名了 provider 却装不上时抛 ProviderConfigError，不静默降级。
    """
    try:
        import onnxruntime as ort
    except ImportError as e:
        raise RuntimeError("需要 onnxruntime：pip install onnxruntime") from e
    path = C.MODELS / C.SEPARATE["model"]
    if not path.exists():
        raise RuntimeError(
            f"模型缺失：{path}\n"
            f"请从 UVR 官方 release 下载 {C.SEPARATE['model']} 放入 models/"
        )
    plan = P.select(C.SEPARATE.get("providers"), available=ort.get_available_providers())
    sess = ort.InferenceSession(str(path), providers=plan["selected"])
    # 以会话实际加载的 provider 为准（请求 CUDA 但缺运行库时 onnxruntime 会退回 CPU）
    return sess, P.record_actual(plan, sess.get_providers())


def decode_audio(src: str, dst: Path, sr: int = 44100) -> None:
    subprocess.run(
        [C.ffmpeg_bin(), "-y", "-v", "error", "-i", src,
         "-ac", "2", "-ar", str(sr), str(dst)],
        check=True,
    )


def separate(wav: Path, out_dir: Path) -> dict:
    import numpy as np

    sr = 44100
    x = wav  # 用 ffmpeg 读成 raw 更稳，避免依赖 soundfile
    raw = subprocess.run(
        [C.ffmpeg_bin(), "-v", "error", "-i", str(x),
         "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"],
        capture_output=True, check=True,
    ).stdout
    mix = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T  # (2, N)

    n_fft, hop = C.SEPARATE["n_fft"], C.SEPARATE["hop"]
    win = np.hanning(n_fft).astype(np.float32)
    sess, provider = load_model()
    print(f"[s6] 推理设备 {provider['provider_used']}"
          f"（{provider['note']}）")

    pad = n_fft // 2
    mixp = np.pad(mix, ((0, 0), (pad, pad)))
    n_frames = 1 + (mixp.shape[1] - n_fft) // hop
    n_bins = n_fft // 2 + 1

    # 一次性 STFT（内存受限时可按 chunk 分段）
    spec = np.zeros((2, n_bins, n_frames), dtype=np.complex64)
    for ch in range(2):
        for t in range(n_frames):
            seg = mixp[ch, t * hop:t * hop + n_fft] * win
            spec[ch, :, t] = np.fft.rfft(seg, n=n_fft)
    spec = spec.reshape(2, n_bins, n_frames)  # (2, F, T)

    dim_f, dim_t = C.SEPARATE["dim_f"], C.SEPARATE["dim_t"]
    chunk, overlap = dim_t, int(C.SEPARATE["overlap_sec"] * sr / hop)
    out_spec = np.zeros_like(spec)
    in_name = sess.get_inputs()[0].name

    t = 0
    while t < n_frames:
        t2 = min(t + chunk, n_frames)
        blk = spec[:, :, t:t2]
        f_pad = dim_f - blk.shape[1]
        t_pad = dim_t - blk.shape[2]
        if f_pad < 0 or t_pad < 0:
            raise RuntimeError("dim_f/dim_t 与 n_fft/hop 不匹配，检查 config.SEPARATE")
        blk_p = np.pad(blk, ((0, 0), (0, f_pad), (0, t_pad)))
        # MDX 期望 (1, 4, F, T)：实部/虚部 × 双声道
        inp = np.concatenate(
            [blk_p.real, blk_p.imag], axis=0
        ).reshape(1, 4, dim_f, dim_t).astype(np.float32)
        pred = sess.run(None, {in_name: inp})[0]  # (1,4,F,T) 人声
        pred = pred.reshape(2, 2, dim_f, dim_t)
        voc = (pred[:, 0] + 1j * pred[:, 1])[:, :blk.shape[1], :blk.shape[2]]
        out_spec[:, :, t:t2] = voc
        if t2 >= n_frames:
            break
        t += chunk - overlap

    def istft(s) -> "np.ndarray":
        import numpy as _np
        L = hop * (s.shape[2] - 1) + n_fft
        acc = _np.zeros((2, L), dtype=_np.float32)
        wsum = _np.zeros(L, dtype=_np.float32)
        for t in range(s.shape[2]):
            frame = _np.fft.irfft(s[:, :, t], n=n_fft) * win
            acc[:, t * hop:t * hop + n_fft] += frame
            wsum[t * hop:t * hop + n_fft] += win ** 2
        wsum[wsum < 1e-8] = 1e-8
        return acc / wsum

    voc_time = istft(out_spec)[:, pad:pad + mix.shape[1]]
    inst_time = mix - voc_time

    def save(arr, path: Path) -> None:
        inter = arr.T.astype("float32").tobytes()
        subprocess.run(
            [C.ffmpeg_bin(), "-y", "-v", "error", "-f", "f32le",
             "-ar", str(sr), "-ac", "2", "-i", "-", str(path)],
            input=inter, check=True,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    save(voc_time, out_dir / "voc.wav")
    save(inst_time, out_dir / "inst.wav")

    def rms(a) -> float:
        import numpy as _np
        return float(_np.sqrt(_np.mean(a ** 2)))

    rv, ri = rms(voc_time), rms(inst_time)
    return {
        "n_fft": n_fft, "hop": hop, "sr": sr,
        "rms_voc": round(rv, 5), "rms_inst": round(ri, 5),
        "voc_ratio": round(rv / (rv + ri + 1e-9), 3),
        "provider": provider,
    }


def main(src: str) -> int:
    tmp = C.WORK / "06_src.wav"
    decode_audio(src, tmp)
    try:
        stats = separate(tmp, C.F_STEM)
    except P.ProviderConfigError as e:
        print(f"[s6] provider 配置有问题，停止：\n{e}", file=sys.stderr)
        return 2
    (C.F_STEM / "stats.json").write_text(json.dumps(stats, indent=2))
    print(f"[s6] 分离完成 voc={stats['rms_voc']} inst={stats['rms_inst']} "
          f"人声占比={stats['voc_ratio']*100:.1f}% "
          f"provider={stats['provider']['provider_used']}")
    if not 0.15 <= stats["voc_ratio"] <= 0.85:
        print("[s6] 警告：人声占比异常，分离结果可能不可用", file=sys.stderr)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python s6_separate.py <source.mp4>", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(main(sys.argv[1]))