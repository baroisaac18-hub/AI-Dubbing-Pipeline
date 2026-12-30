# 故障排查 / Troubleshooting

按报错特征查。每条给出：**症状 → 原因 → 处理**。

---

## 编排与导入

### `ModuleNotFoundError: No module named 'config'`
**原因**：在 skills 子目录里直接跑脚本，仓库根不在 `sys.path`。
**处理**：从仓库根执行，或用编排器（它会设 `PYTHONPATH`）：
```bash
PYTHONPATH=. python skills/source-validation/probe.py src.mp4
```

### `未知阶段 sX，可用: s1, ..., s9`
**原因**：`--from` / `--only` 拼写错误。
**处理**：`--dry-run` 先看合法阶段列表。

### schema 校验失败，退出码 3
**原因**：上一阶段落盘的 JSON 结构与 `pipeline/schemas/` 不符。
**处理**：直接打开报错的 `work/0X_*.json` 对照 schema。常见是手工编辑译文时
破坏了结构（例如把数组改成对象）。临时跳过校验用 `--skip-schema`，但**不要**
在交付流程里跳过。

---

## S1 / S8 · 画面

### `ffprobe 失败` / `ffmpeg 未找到`
**处理**：
```bash
apt install ffmpeg            # 或
export DUB_FFMPEG=/opt/ffmpeg/bin/ffmpeg
```
确认 `ffprobe` 与 `ffmpeg` 同目录（S1 由 ffmpeg 路径推导 ffprobe）。

### 成片画面被拉伸或黑边
**原因**：源片不是 1440×1920，走了 `scale+crop` 兜底分支。
**处理**：核对 `01_probe.json` 的 `video.width/height`，按实际宽度算 crop 的 x 偏移，
写进 `config.VIDEO["crop"]`。

### `G02_分辨率 FAIL`
**处理**：看 `ffprobe output/final_1080x1920.mp4` 的实际尺寸。多数是
`setsar=1` 缺失导致 SAR 不一致，或源片带旋转元数据（`rotate`）未处理——
加 `-vf "...,setsar=1"` 或先 `-metadata:s:v rotate=0` 转码一次。

---

## 语言对与推理设备

### `tesseract 缺少语言包: chi_sim`
**原因**：`LANG["source"]` 对应的语言包没装。现在这条会在抽帧**之前**报出来——
缺包时 tesseract 不抛错、只返回空文本，早先的版本会一路跑出"没有台词"的成品。
**处理**：按报错里给的命令装，例如
```bash
apt install tesseract-ocr-chi-sim      # 中文简体
apt install tesseract-ocr-ara          # 阿拉伯语
tesseract --list-langs                 # 核对
```

### `未收录的源语言 'xx'：不知道它对应哪个 tesseract 语言包`
**处理**：在 `config.OCR["lang"]` 里直接写包名（`tesseract --list-langs` 里的那个），
多语言混排写 `eng+chi_sim`。

### `未收录的目标语言 'xx'：不知道用哪个 edge-tts 音色`
**处理**：`edge-tts --list-voices | grep -i xx` 找音色，写进 `config.TTS["voice"]`。

### `未收录的目标语言 'xx'：没有可信的长度比边界`
**处理**：在 `config.LINES` 里同时写 `ratio_min` 与 `ratio_max`（字符数比）。
先跑一遍看 `04_lines.json` 的 `ratio` 分布，别拍脑袋。

### `音色名 'Hamed' 不像 edge-tts 的音色`
**原因**：`TTS["voice"]` 少写了 locale 和 `Neural` 后缀。
**处理**：用 `edge-tts --list-voices` 的完整名，如 `ar-SA-HamedNeural`。

### `config.SEPARATE['providers'] 指定了 ['CUDAExecutionProvider']，但当前 onnxruntime 只提供 [...]`
**原因**：装了 CPU 版 onnxruntime，或显式点名的 provider 在当前平台不存在。
**处理**：装对应变体（`onnxruntime-gpu` / `onnxruntime-directml` /
`onnxruntime-silicon`），或把 `providers` 改回 `[]` 走自动。

### 报告里 `identity.runtime.provider_used` 是 CPU，但机器有 GPU
**原因**：`06_stems/stats.json` 的 `provider.fell_back` 为 `true` —— 请求了 CUDA，
但系统缺 CUDA/cuDNN 运行库，onnxruntime 打印警告后退回了 CPU。
**处理**：看 `06_stems/stats.json` 的 `note`；装齐 CUDA 运行库，或先把
`SEPARATE["providers"]` 显式写死以便失败得明显。

### `identity.runtime.provider_used` 是 `unavailable`
**原因**：`06_stems/stats.json` 不存在（S6 没跑）或是改造前的旧产物。
**处理**：跑完 S6 再跑 S9；这一项缺失不会把结论改成 FAIL，但报告会说明。

### `translation.mode=model 但环境变量 DUB_TRANSLATE_API_KEY 没有设置`
**原因**：开了模型补译却没配 key。**这时一句译文都不会产出**（不会拿原文顶上）。
**处理**：导出 key 后 `--from s4`；不想用模型就把 `mode` 改回 `supplied` 并自己写
`work/04_trans.tsv`。

### 模型补译后仍有缺译
**原因**：模型没回全部键，或回的键对不上卡片 ID。没回的句子仍算缺译（退出码 1）。
**处理**：重跑会先读缓存 `work/04_trans_model.tsv`，只补真正缺的；也可以手工把
剩下的句子写进 `04_trans.tsv`（主译稿优先于模型结果）。

---

## S2 · OCR

### 识别结果全是乱码或空
**原因**：tesseract 语言包不对（装的是 A 语言，识别的是 B 语言），或字幕带没裁到。
**处理**：先看 S2 启动时打印的 `OCR 语言包 xxx` 是不是你要的；
`tesseract --list-langs` 核对；再核对 `y0/y1`。

### 抓到了不属于台词的文字（免责声明、台标、水印）
**原因**：`y0/y1` 字幕带包含底部条带。
**处理**：把 `y0/y1` 收紧到真实字幕区；同时把固定文本加进
`config.LINES["skip_patterns"]`，让它即使被识别也不参与配音。

### 同一句字幕被切成两三条
**原因**：抽帧频率低于字幕切换速度，或 `merge_gap_sec` 太小。
**处理**：`fps` 提到 3~4，`merge_gap_sec` 提到 0.8~1.0。

### 时间轴整体偏移 0.2~0.5s
**原因**：OCR 抽帧时间戳按 `i/fps` 计算，未计入 ffmpeg `fps` 滤镜的起始偏移。
**处理**：把 `02_ocr.json` 的 start/end 整体减去实测偏移量；或在 S4 前加一步
平移。用成片波形对齐可精确测量。

---

## S3 / S4 · 字幕卡与译文

### `[s4] 缺译: C001,C002,...` 并停在 S4
**这是预期行为**。按 `WORKFLOW.md` 生成 `work/04_trans.tsv` 后 `--from s4`。

### `ratio=4.8` 被判异常
**原因**：译文过长（意译扩展）或源文过短（漏识别）。注意边界是**按目标语言**取的
（ar 1.0~3.2、en 1.5~6.0、ja 0.7~2.2 …），同一个 4.8 在 en 下是合格的。
**处理**：优先**缩短阿语**（阿语信息密度高于中文的刻板印象常导致冗余），
而不是放宽 `ratio_max`。放宽阈值等于接受配音塞不进时间窗。

### `ratio=0.6` 被判异常
**原因**：漏译，或译文只覆盖了半句。
**处理**：回看 `03_cards.json` 里该卡的完整中文，补全译文。

### 专名每次写法不同（换声错觉）
**处理**：建一张专名表，S4 回填时统一替换。例：
`جنجن` / `جينجين` → 统一为 `جينجين`。并在 QC 里人工抽查前 20 句。

---

## S5 · TTS

### `需要 edge-tts：pip install edge-tts`
**处理**：`pip install edge-tts`。注意 edge-tts 依赖微软在线服务，**需要网络**；
离线环境无解，需改用本地 TTS（见 docs/known-limitations.md #18）。

### 合成成功但人声很轻、被伴奏盖住
**原因**：跳过了裁静音+归一（或改了 `loudnorm` 为 -14）。
**处理**：确认 `postprocess()` 两步都在：`silenceremove ×2`（去首尾）+ `loudnorm=I=-17`。

### 大量句子 `x1.6` 超 tempo 限
**原因**：译文太长，不是 TTS 问题。
**处理**：回 S4 缩短译文。硬拉 tempo 到 1.6 会明显失真，属于不可交付质量。

### 单句 403 / 超时
**原因**：edge-tts 限流。
**处理**：`s5` 里已按句 try/except，失败句会记进 `index.json` 的 `ok:false`；
重跑 `--from s5` 会重做全部（幂等覆盖）。批量大时在句间加 200~500ms 间隔。

---

## S6 · 分离

### `模型缺失：models/UVR-MDX-NET-Inst_HQ_3.onnx`
**处理**：从 UVR 官方发布页下载后放入 `models/`。仓库不收录权重（体积与许可）。

### `dim_f/dim_t 与 n_fft/hop 不匹配`
**原因**：改了 `n_fft` 没同步 `dim_f`。三者是绑定关系。
**处理**：恢复默认 `n_fft=7680, hop=1024, dim_f=3072, dim_t=256`。换模型时必须
重新按该模型输入维度反推，不能沿用。

### 分离后 `voc_ratio=0.05`（几乎没人声）
**原因**：模型未加载成功（静默返回接近零的输出）或 `n_fft` 不匹配。
**处理**：检查 `06_stems/stats.json`；正常应在 0.15~0.85。低于 0.15 一律视为失败，
不要带着坏伴奏继续混音。

### 内存被打满 / OOM
**原因**：整段 STFT 一次性驻留。3.5GB 环境下超过约 5 分钟素材就会吃紧。
**处理**：把 S6 的 STFT 改为按 `chunk_sec` 分段做正变换，落盘中间谱再算；
或先切分源片再分别处理、最后拼接伴奏。

---

## S7 · 混音

### 人声忽大忽小
**原因**：某几句的 `loudnorm` 失败（ffmpeg 单遍 loudnorm 有波动）。
**处理**：确认 S5 每句都过了 `postprocess`；必要时改两遍 loudnorm。

### 伴奏在人声尾部"抽气"
**原因**：`duck_release_ms` 太短。
**处理**：从 260 提到 400。

### 单声道播放时人声变薄
**原因**：Haas 展宽的相位差在 mono 折叠时产生梳状滤波。
**处理**：`haas_delay_ms` 降到 6~8，或对交付版关闭 Haas（`haas_gain=0`）。

---

## S8 / S9 · 封装与质检

### `G04_人声RMS FAIL`（成片几乎无声）
**处理**：先看 `07_mix.wav` 是否有声。有声 → 封装时 `-map` 选错音轨；
无声 → 回 S7 查 `placed` 是否为 0（TTS 文件缺失）。

### `G07_覆盖率 FAIL`
**处理**：`04_lines.json` 里 `dubtable=true` 但 `ready=false` 的句子即缺口。
逐条补译或确认它本不该配音（那应加进 `skip_patterns`）。

### `G12_音画偏移 FAIL`
**原因**：`-shortest` 把音轨截断，或混音时长与视频不等。
**处理**：比对 `07_mix.wav` 与源片时长；若混音短，回 S7 补静音到视频全长。

### `G10_tempo超限` 但听感没问题
**阈值是经验值**（≤10 句）。若确实只是几句短促对话，可在 commit 里说明后
把阈值提到 12~15；但**不要**直接关掉该闸门。

---

## 环境级

### 磁盘配额耗尽 / `Disk quota exceeded`
**原因**：反复重跑累积中间产物。
**处理**：`du -sh work/* | sort -rh | head`，清掉大件后重跑。注意
`work/04_trans.tsv` 是人工产出，不要顺手删。

### 容器重启后依赖和模型全没了
**原因**：写在了 `/tmp`。
**处理**：模型放 `models/`、二进制放 `skills/bin/`，都在仓库内（相对路径跟随
`DUB_ROOT`），不要用系统临时目录。