"""s8_encode.py — 视频封装（裁切/缩放 + 混音 + 两遍 loudnorm + x264）。

输出：output/final_1080x1920.mp4（竖屏标准规格）
"""
from __future__ import annotations

import json
import subprocess
import sys

import config as C


def build(src: str, mix: str, dst) -> list[str]:
    probe = json.loads(C.F_PROBE.read_text()) if C.F_PROBE.exists() else {}
    v = probe.get("video", {})
    need_crop = (not probe.get("is_target_size")) and v.get("width") == 1440

    vf_parts = []
    if need_crop:
        vf_parts.append(f"crop={C.VIDEO['crop']}")
    elif not probe.get("is_target_size"):
        vf_parts.append(
            f"scale={C.VIDEO['target_w']}:{C.VIDEO['target_h']}:force_original_aspect_ratio=increase"
        )
        vf_parts.append(f"crop={C.VIDEO['target_w']}:{C.VIDEO['target_h']}")
    vf_parts.append("setsar=1")
    vf = ",".join(vf_parts)

    return [
        C.ffmpeg_bin(), "-y", "-v", "error",
        "-i", src, "-i", mix,
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", vf,
        "-c:v", C.ENCODE["vcodec"],
        "-crf", str(C.ENCODE["crf"]),
        "-preset", C.ENCODE["preset"],
        "-pix_fmt", C.ENCODE["pix_fmt"],
        "-c:a", C.ENCODE["acodec"],
        "-b:a", C.ENCODE["abitrate"],
        "-af", f"loudnorm={C.ENCODE['loudnorm']}",
        "-movflags", "+faststart",
        "-shortest",
        str(dst),
    ]


def main(src: str) -> int:
    if not C.F_MIX.exists():
        print("缺少 07_mix.wav，请先运行 s7_mix.py", file=sys.stderr)
        return 2
    cmd = build(src, str(C.F_MIX), C.F_FINAL)
    print("[s8] 开始封装…")
    r = subprocess.run(cmd)
    if r.returncode != 0:
        print("封装失败", file=sys.stderr)
        return 1
    size = C.F_FINAL.stat().st_size / 1024 / 1024
    print(f"[s8] 完成 {C.F_FINAL} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python s8_encode.py <source.mp4>", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(main(sys.argv[1]))