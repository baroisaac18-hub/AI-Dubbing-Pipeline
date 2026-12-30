# 配置 / Configuration

所有可调参数集中在仓库根 `config.py`。脚本内不含硬编码常量。

## 环境变量（路径覆盖）

| 变量 | 默认 | 作用 |
|---|---|---|
| `DUB_ROOT` | `config.py` 所在目录 | 仓库根，用于定位 skills / work |
| `DUB_WORK` | `<ROOT>/work` | 中间产物目录 |
| `DUB_OUT` | `<ROOT>/output` | 交付物目录 |
| `DUB_MODELS` | `<ROOT>/models` | 模型权重目录（不入库） |
| `DUB_SKILLS` | `<ROOT>/skills` | 外部二进制查找位置 |
| `DUB_FFMPEG` | 自动探测 | ffmpeg 绝对路径 |

`ffmpeg_bin()` 的解析顺序：`DUB_FFMPEG` → `skills/bin/ffmpeg` → 系统 PATH。
三者都找不到会**抛错**，不会静默降级——静默降级会让整条流水线跑出空结果。

## 参数分组

### `LANG` — 语言对

| 键 | 默认 | 说明 |
|---|---|---|
| `source` | `zh` | 源片字幕语言（BCP-47 主子标签） |
| `target` | `ar` | 译文与配音语言 |

改这一处，S2 的 OCR 语言包、S4 的长度比边界、S5 的音色一起换。默认 `zh → ar`
与改造前逐字节一致。查表在 `pipeline/runtime/languages.py`，代码大小写与
`-` `_` 都不敏感（`zh-TW` 会当成 `zh-hant`）。

表里没有的语言不猜，直接报错并指出该在哪个键上覆盖：

| 情况 | 报错指向 |
|---|---|
| 源语言没有 tesseract 包映射 | `config.OCR["lang"]` |
| 目标语言没有音色映射 | `config.TTS["voice"]` |
| 目标语言没有长度比边界 | `config.LINES` 的 `ratio_min` / `ratio_max` |

长度比边界查两级，见 `pipeline/runtime/languages.py`：

1. **按语言对**（`RATIO_PAIRS`）——源文不是汉语时，长度差是两种语言共同决定的。
   已收录 41 对，含两个实测对：`zh→ar`（1.0~3.2）、`en→ar`（0.4~1.0），以及
   `zh→en`、`en→zh`、`ja→ar`、`es→fr` 等常见邻居。
2. **按目标语言**（`RATIO_BOUNDS`）——该对没收录时兜底，这层假设源语言是汉语。

报告里的 `ratio_basis` 说明边界是从哪一级来的：`pair`（语言对表）/ `target`
（目标语言表兜底）/ `config`（你在 `LINES` 里写死的）。看到 `target` 而源语言
又不是汉语，就说明该对还没收录，值得显式覆盖一次。

已收录：`ar he fa ur en es fr de it pt nl ca ru uk pl cs sk ro hu bg hr sr el tr
ja ko zh zh-hant th vi id ms tl hi bn ta te ne si km lo my am sw af ka kk uz az hy
sv da fi no`。

### `VIDEO` — 画面规格

| 键 | 默认 | 说明 |
|---|---|---|
| `target_w/h` | 1080 / 1920 | 交付竖屏规格 |
| `crop` | `1080:1920:180:0` | 源片 1440×1920 中心裁切（x=(1440-1080)/2=180） |
| `fps` | 30 | 仅用于核对，不重采样 |
| `scale_if_needed` | True | 源片非 1440 宽时走 scale+crop 兜底 |

### `OCR` — 字幕抽取

| 键 | 默认 | 调参建议 |
|---|---|---|
| `fps` | 2.0 | 口语字幕 2fps 足够；密集弹幕式字幕需 4fps |
| `y0/y1` | 1000 / 1600 | **必须按片调**，同剧不同集也会漂 |
| `min_score` | 0.45 | 字体花哨时降到 0.35，误识别多时升到 0.55 |
| `lang` | `None` | `None` = 按 `LANG["source"]` 查表（zh → `chi_sim`）。写包名即覆盖，混排可写 `eng+chi_sim` |
| `psm` | 7 | 单行；多行字幕用 6 |
| `merge_gap_sec` | 0.6 | 相邻同文本合并窗口 |
| `min_dur_sec` | 0.35 | 低于此时长视为噪声帧 |

### `LINES` — 断句与译文校验

| 键 | 默认 | 说明 |
|---|---|---|
| `ratio_min/max` | `None` / `None` | `None` = 先按语言对查（zh→ar 是 1.0/3.2，en→ar 是 0.4/1.0），再按目标语言兜底。**字符数**比，是硬闸门，别为赶进度放宽；两边都查不到必须成对写死 |
| `dubtable_min_zh` | 4 | 源文字符数下限（键名带 `_zh` 是历史遗留，对其他源语言同样适用） |
| `skip_patterns` | 免责声明/备案号等 | 命中即标记不可配音。**是源语言的正则**，换源语言时按项目重写 |
| `trans_file` | `work/04_trans.tsv` | 主译稿 |
| `trans_supp_file` | `work/04_trans_supp.tsv` | 补译（覆盖主译稿同 ID） |
| `translation.mode` | `supplied` | `supplied` = 只认人给的译稿，缺译即阻塞；`model` = 允许模型补译 |
| `translation.model` | `gpt-4o-mini` | 兼容 OpenAI `/chat/completions` 的模型名 |
| `translation.base_url` | `https://api.openai.com/v1` | 接口地址（可指向自建/兼容服务） |
| `translation.api_key_env` | `DUB_TRANSLATE_API_KEY` | 从环境变量读 key，不落盘、不写进报告 |
| `translation.timeout_sec` | 60 | 单次请求超时 |
| `translation.batch_size` | 20 | 每次请求送多少句 |

#### 译文来源三档

| `mode` | 有 key | 行为 |
|---|---|---|
| `supplied`（默认） | — | 只读 `04_trans.tsv` / `04_trans_supp.tsv`；缺译退出码 1，流水线停 |
| `model` | 有 | 只给缺译句补译，结果缓存到 `work/04_trans_model.tsv`，重跑不重复计费 |
| `model` | 无 | 退出码 2 并说明缺哪个环境变量；**不产出任何译文** |

每句的 `trans_source`（`supplied` / `supplied_supp` / `model` / `missing`）写进
`04_lines.json`，并在质检报告的 `identity.languages.translation_sources` 里汇总。
模型只回了一部分时，没回的句子仍然算缺译——不会用原文或空串顶上。

### `TTS` — 语音合成

| 键 | 默认 | 说明 |
|---|---|---|
| `voice` | `None` | `None` = 按 `LANG["target"]` 查表（ar → `ar-SA-HamedNeural`）。写音色名即覆盖，如女声 `ar-SA-ZariyahNeural`；名字格式不对会在合成前报错 |
| `silence_thresh_db` | -45 | 必须裁静音，见 known-limitations #1 |
| `loudnorm` | `I=-17:TP=-1.5:LRA=11` | 单句归一标尺，不是成片标尺 |
| `max_tempo` | 1.4 | 超过即计入 G10，不自动拉伸 |

### `SEPARATE` — 分离

| 键 | 默认 | 说明 |
|---|---|---|
| `providers` | `[]` | onnxruntime 执行提供者。`[]` = 自动（CUDA → DirectML → CoreML → CPU）；写名字即显式指定，装不上会报错 |
| `n_fft` | 7680 | **由模型输入维度反推，改则需同步 dim_f/dim_t** |
| `hop` | 1024 | n_fft 的 1/7.5 左右，过大会糊 |
| `dim_f/dim_t` | 3072 / 256 | 必须与 ONNX 一致 |
| `chunk_sec` / `overlap_sec` | 12 / 1 | 块长与交叉淡化区 |

### `MIX` — 混音

| 键 | 默认 | 说明 |
|---|---|---|
| `bg_base_db` | -3.0 | 伴奏基准（相对人声 0dB） |
| `duck_depth_db` | -9.0 | 人声段压伴奏量 |
| `duck_attack/release_ms` | 40 / 260 | release 太短有抽气感，太长人声尾闷 |
| `haas_delay_ms` / `haas_gain` | 12 / 0.18 | 立体声展宽；做单声道兼容需复核梳状滤波 |

### `ENCODE` — 封装

| 键 | 默认 | 说明 |
|---|---|---|
| `crf` | 21 | 竖屏短视频甜点值；18 更清晰但体积翻倍 |
| `preset` | medium | 受限 CPU 可改 veryfast（质量略降） |
| `loudnorm` | `I=-14:TP=-1.5:LRA=11` | 平台投放标准（**成片**标尺，区别于 TTS 的 -17） |

### `QC` — 闸门阈值

见 [`QUALITY_GATES.md`](QUALITY_GATES.md)。改阈值必须在 commit message 里写明
原因与影响面。

## 推理设备怎么选

`SEPARATE["providers"]` 为空时走自动：

1. 读 `onnxruntime.get_available_providers()`；
2. 按 `CUDAExecutionProvider` → `DmlExecutionProvider` → `CoreMLExecutionProvider`
   的顺序取第一个可用的，末尾挂 `CPUExecutionProvider` 兜底；
3. 一个加速器都没有 → 只请求 CPU，**不报错、不打印警告**，与改造前一致。

显式写名字时按写的来，但名字不在可用列表里会抛 `ProviderConfigError`：显式点名
CUDA 却悄悄跑 CPU，是最难发现的一类"以为加速了其实没有"。

"实际用了哪个"以 `InferenceSession.get_providers()` 为准（请求 CUDA 但系统缺
CUDA 运行库时 onnxruntime 会退回 CPU）。结果写进 `06_stems/stats.json` 的
`provider` 字段，S9 再抄进 `qc_report.json` 的 `identity.runtime`：

```json
"runtime": {
  "provider_used": "CPUExecutionProvider",
  "source": "auto",
  "requested": ["CUDAExecutionProvider", "CPUExecutionProvider"],
  "actual": ["CPUExecutionProvider"],
  "fell_back": true,
  "accelerated": false,
  "available": ["CUDAExecutionProvider", "CPUExecutionProvider"],
  "note": "自动：可用加速器 CUDAExecutionProvider；请求 CUDAExecutionProvider，实际会话使用 CPUExecutionProvider（多半是缺对应运行库）"
}
```

装了 `onnxruntime-gpu` 才会有 `CUDAExecutionProvider`；DirectML 在 Windows 上
装 `onnxruntime-directml`；CoreML 用 macOS 的 `onnxruntime-silicon`。

## 两套 loudnorm 为什么不同

| 阶段 | 目标 | 值 |
|---|---|---|
| S5 单句 | 让每句彼此等响，便于混音对齐 | `I=-17` |
| S8 成片 | 平台投放响度标准 | `I=-14` |

用 -14 做单句归一，会导致混音后整体过响；用 -17 做成片，会上平台被压。
两者职责不同，不要统一。

## 覆盖方式（当前版本）

```bash
DUB_WORK=/data/job1/work DUB_OUT=/data/job1/out \
  python -m pipeline.orchestration.orchestrator source.mp4
```

`examples/sample-config.json` 是**文档化默认值**，尚未实现"用 JSON 覆盖常量"
的加载逻辑（见 docs/known-limitations.md #17）。需要多套配置并存时，建议用
环境变量切换工作目录，而不是在同一目录改常量。