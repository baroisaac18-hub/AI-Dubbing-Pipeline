# AI-Dubbing-Pipeline

Nine-stage pipeline that re-dubs a vertical video into another language: OCR the
burned-in subtitles, segment them, translate, synthesise speech, separate the original
voice from the music, mix, encode, then gate the result on 12 automatic checks. The
default language pair is Chinese to Arabic; the pair is one config value.

Built for a cheap box: 2 vCPU, ~3.5 GB RAM, no GPU needed, no torch. Stem separation is
a UVR-MDX-Net ONNX model driven by numpy STFT code. If a GPU is present, onnxruntime
uses it automatically, and the QC report records which provider actually ran.

Quickstart (needs ffmpeg, tesseract plus your source language pack, and the ONNX model
in `models/`):

    pip install -r requirements.txt
    python -m pipeline.orchestration.orchestrator source.mp4

The first run stops at stage 4 and reports missing translations. That is by design: the
pipeline does not invent dialogue by default. Write `work/04_trans.tsv`, then rerun with
`--from s4`.

Tests (no media, no GPU, no network):

    python tests/unit/test_cards_and_lines.py
    python tests/unit/test_languages_and_providers.py
    python tests/quality/test_gates.py
    python tests/quality/test_stage_contracts.py
    python tests/integration/test_offline_flow.py

Before you run it, two known limits:

- Stage 6 (stem separation) stops on the shipped `n_fft` value: the model expects a
  different frequency-bin count, and the correct number can only be confirmed against the
  real `.onnx`. It fails loudly rather than producing a wrong separation. See
  `docs/known-limitations.md`, item 28.
- Only Chinese to Arabic has been run end to end on real media. Other pairs go through the
  same code, but their length-ratio bounds are estimates until you calibrate them on your
  own material.

Detailed docs are in Chinese for now: `CONFIGURATION.md`, `WORKFLOW.md`,
`QUALITY_GATES.md`, `ARCHITECTURE.md`, and `docs/known-limitations.md`, which is the
most useful of them.

---

## 中文文档 / Chinese docs

竖屏短视频配音重制流水线。九阶段、参数集中、12 项质检闸门、有 GPU 用 GPU、没 GPU 用 CPU。

Re-dub vertical videos (1080×1920): OCR hard subtitles → segment → translate →
TTS → stem separation → mix → encode → QC. **默认语言对是 zh → ar**（与改造前一致），
语言对可配置，见下文「语言对」。

---

## 特性

| 项 | 说明 |
|---|---|
| 目标环境 | 2 vCPU / ~3.5GB RAM / 有无 GPU 都能跑 / 不依赖 torch |
| 语言对 | 配置项 `LANG`，默认 `zh → ar`；OCR 包、音色、长度比边界随之切换 |
| 分离 | UVR-MDX-NET ONNX + numpy 手写 STFT/ISTFT（不用 demucs） |
| 推理设备 | onnxruntime：CUDA → DirectML → CoreML → CPU，自动选，可显式覆盖 |
| TTS | edge-tts，按目标语言取音色（默认 `ar-SA-HamedNeural`，需联网） |
| OCR | tesseract + pytesseract，语言包由源语言决定（默认 `chi_sim`） |
| 封装 | ffmpeg / x264 / aac，两遍 loudnorm |
| 质检 | 12 项闸门，任一 FAIL 即不出片；报告记下语言对与实际推理设备 |

## 目录

```
AI-Dubbing-Pipeline/
├── README.md  LICENSE  ARCHITECTURE.md  WORKFLOW.md
├── QUALITY_GATES.md  CONFIGURATION.md
├── config.py                     ← 唯一参数源
├── skills/                       ← 九个阶段，每个一目录
│   ├── source-validation/         S1 源片核对
│   ├── subtitle-extraction/       S2 硬字幕 OCR
│   ├── subtitle-processing/       S3 字幕卡构建
│   ├── arabic-localization/       S4 断句 + 译文回填 + 长度比校验（目录名为历史遗留）
│   ├── tts-generation/            S5 目标语 TTS
│   ├── audio-separation/          S6 伴奏分离
│   ├── audio-mixing/              S7 混音
│   ├── video-rendering/           S8 封装
│   └── quality-control/           S9 12 项闸门
├── pipeline/
│   ├── schemas/                   ← 5 个 JSON Schema（阶段间契约）
│   ├── validators/                ← 轻量校验器（无外部依赖）
│   ├── runtime/                   ← languages.py 语言对解析 / providers.py 推理设备
│   └── orchestration/             ← stages.py 注册表 + orchestrator.py
├── tests/{unit,integration,quality}/
├── docs/{known-limitations,troubleshooting,production-example}.md
└── examples/sample-config.json
```

## 快速开始

```bash
# 1 依赖（有 GPU 时把 onnxruntime 换成 onnxruntime-gpu）
pip install -r requirements.txt
apt install ffmpeg tesseract-ocr tesseract-ocr-chi-sim   # 语言包按源语言装

# 2 模型（不入库）
mkdir -p models
# 下载 UVR-MDX-NET-Inst_HQ_3.onnx 放入 models/

# 3 看计划
python -m pipeline.orchestration.orchestrator source.mp4 --dry-run

# 4 跑
python -m pipeline.orchestration.orchestrator source.mp4
```

首次跑到 **S4 会停**并报告缺译——这是设计行为，默认不替你翻译。
按 [`WORKFLOW.md`](WORKFLOW.md) 产出 `work/04_trans.tsv` 后重跑：

```bash
python -m pipeline.orchestration.orchestrator source.mp4 --from s4
```

## 语言对（默认 zh→ar）

改 `config.py` 的一处，三个阶段一起跟着变：

```python
LANG = {"source": "zh", "target": "ar"}   # 换成 {"source": "en", "target": "es"} 即可
```

| 阶段 | 由语言对推导的东西 | 显式覆盖键 |
|---|---|---|
| S2 OCR | tesseract 语言包（zh → `chi_sim`，ar → `ara`，en → `eng` …） | `OCR["lang"]` |
| S4 长度比 | 该语言对的字符数比边界（zh→ar 1.0~3.2、en→ar 0.4~1.0、zh→en 2.0~5.5 …），未收录对退回目标语言表 | `LINES["ratio_min"/"ratio_max"]` |
| S5 TTS | edge-tts 音色（ar → `ar-SA-HamedNeural` …） | `TTS["voice"]` |

表里没有的语言**不会瞎猜**：直接报错，并告诉你该在哪个键上写死。查表在
`pipeline/runtime/languages.py`，每个条目的依据（实测 / 启发式）写在旁边。

长度比的边界先按语言对查（`zh→ar` 与 `en→ar` 是实测值），再按目标语言兜底；
其余多数是按字符密度给的启发式初值，换语言前先在自己素材上校准，报告的
`ratio_basis` 会写明这条边界是从哪一级来的。

已知不处理的地方（不做字幕烧制、不做 bidi 重排、不做阿拉伯字形整形）列在
[`docs/known-limitations.md`](docs/known-limitations.md)。

## 推理设备（有 GPU 就用，没有就用 CPU）

`config.SEPARATE["providers"] = []` 是自动模式：按 CUDA → DirectML → CoreML →
CPU 的顺序取第一个 `onnxruntime.get_available_providers()` 报告可用的，CPU 兜底。
一个加速器都没有时就是纯 CPU，**行为与改造前完全一致，不报错也不提示**。

显式写了名字（如 `["CUDAExecutionProvider"]`）却装不上时**报错**，不静默降级。
实际用哪个以会话的 `get_providers()` 为准，写进 `06_stems/stats.json`，再抄进
`qc_report.json` 的 `identity.runtime`，所以一份报告能说清是谁跑出来的。

## Agent Platform Layer (6 Components)

In addition to the nine-stage batch CLI (`pipeline.orchestration.orchestrator`), the repository
now ships six dependency-free modules for agent-driven execution:

| Component | Module | Purpose |
|---|---|---|
| Tool Contract | [`pipeline/contracts/tool_contract.py`](pipeline/contracts/tool_contract.py) | OpenAI/MCP-compatible schemas (`export_openai_tools()`) + fail-closed `validate_tool_call()` |
| Input Validation | [`pipeline/validators/input_validator.py`](pipeline/validators/input_validator.py) | Pre-flight video file + `config.py` invariant validation with SHA-256 bindings |
| Job Manager | [`pipeline/jobs/job_manager.py`](pipeline/jobs/job_manager.py) | Isolated per-job `work/`/`output/` workspaces, atomic `job.json`, guarded state transitions |
| Execution Engine | [`pipeline/orchestration/engine.py`](pipeline/orchestration/engine.py) | Connects validation, job state, timeouts, retries, artifact/schema checks, and evidence |
| Evidence Report | [`pipeline/evidence/report.py`](pipeline/evidence/report.py) | Verifiable `evidence_report.json` bound to `source_sha256`, `config_sha256`, and artifact SHA-256s |
| Error Recovery | [`pipeline/recovery/recovery.py`](pipeline/recovery/recovery.py) | Deterministic classification (`TRANSIENT`, `USER_ACTION`, `BLOCKED`, `FATAL`), bounded backoff, and `resume_job()` |

## 文档

| 文件 | 内容 |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | 分层、三个设计决定及其理由、数据流、有意排除项 |
| [`WORKFLOW.md`](WORKFLOW.md) | 九阶段输入输出、断点续跑、译文比约束 |
| [`QUALITY_GATES.md`](QUALITY_GATES.md) | 12 项闸门的阈值、数据来源、失败含义 |
| [`CONFIGURATION.md`](CONFIGURATION.md) | 全部参数分组说明、语言对与推理设备、两套 loudnorm 的区别 |
| [`docs/known-limitations.md`](docs/known-limitations.md) | 16+ 条真实踩坑记录（最有价值的部分） |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | 按报错特征查的处理表 |
| [`docs/production-example.md`](docs/production-example.md) | 一次真实作业的全过程与时间账 |

## 测试

```bash
python tests/unit/test_cards_and_lines.py            # S3/S4 逻辑（无需 ffmpeg）
python tests/unit/test_languages_and_providers.py    # 语言对 / 推理设备 / 译文来源
python tests/quality/test_gates.py                   # 12 闸门反向用例 + 身份绑定
python tests/quality/test_stage_contracts.py         # 4 份阶段契约的反向用例
python tests/integration/test_offline_flow.py        # 数据流贯通（无媒体）
```

CI（`.github/workflows/self-check.yml`）只跑上述离线测试 + 语法校验。
完整九阶段需要 ffmpeg / tesseract / 模型 / 真实源片，不在 CI 中执行。

## 不做什么

- **不内置机器翻译**：译文质量决定成品质量，必须外部可控
- **不做唇形同步**：Wav2Lip 属另一条产品线
- **不做字幕渲染**：本流水线替换音轨，不烧画面文字
- **不做 Web UI / 服务端**：这是批处理工具，状态就是文件

## 许可

MIT。模型权重、ffmpeg、Tesseract 数据不在本仓库，遵循各自上游许可。