"""s1_probe.py — 源片核对。

产出 01_probe.json：源片指纹、时长、分辨率、帧率、音轨规格、是否符合目标竖屏规格。
不改动任何媒体，只读。

source_sha256 是下游 S9 质检报告用来绑定"这份报告评的是哪条源片"的依据，
没有它 S9 拒绝给结论（BLOCKED）。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

import config as C


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ffprobe_json(path: str) -> dict:
    cmd = [
        C.ffmpeg_bin().replace("ffmpeg", "ffprobe")
        if C.ffmpeg_bin().endswith("ffmpeg") else "ffprobe",
        "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", path,
    ]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"ffprobe 失败: {out.stderr.strip()[:400]}")
    return json.loads(out.stdout)


def main(src: str) -> int:
    info = ffprobe_json(src)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if v is None:
        print("源片无视频流", file=sys.stderr)
        return 2

    num, den = (v.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    rec = {
        "src": src,
        "source_sha256": sha256_file(src),
        "source_size_bytes": os.path.getsize(src),
        "duration": float(info["format"].get("duration", 0.0)),
        "video": {
            "codec": v.get("codec_name"),
            "width": int(v["width"]),
            "height": int(v["height"]),
            "fps": round(fps, 3),
            "pix_fmt": v.get("pix_fmt"),
        },
        "audio": None if a is None else {
            "codec": a.get("codec_name"),
            "sample_rate": int(a.get("sample_rate", 0)),
            "channels": int(a.get("channels", 0)),
        },
        "is_target_size": (int(v["width"]) == C.VIDEO["target_w"]
                           and int(v["height"]) == C.VIDEO["target_h"]),
    }
    C.F_PROBE.write_text(json.dumps(rec, ensure_ascii=False, indent=2))
    print(f"[s1] {rec['video']['width']}x{rec['video']['height']} "
          f"{rec['duration']:.2f}s {rec['video']['fps']}fps "
          f"sha256={rec['source_sha256'][:12]} → {C.F_PROBE.name}")
    if a is None:
        print("[s1] 警告：源片无音轨，S6 分离将无输入", file=sys.stderr)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python s1_probe.py <source.mp4>", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(main(sys.argv[1]))