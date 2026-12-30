# 工作流 / Workflow

九个阶段，顺序固定，任一失败即停。

## 总览

| # | 阶段 | skill | 输入 | 输出 | 人工介入点 |
|---|---|---|---|---|---|
| S1 | 源片核对 | `source-validation` | 源视频 | `01_probe.json` | 分辨率/帧率异常时 |
| S2 | 硬字幕抽取 | `subtitle-extraction` | 源视频 | `02_ocr.json` | 字幕带 y 坐标需按片调；语言包要装 |
| S3 | 字幕卡构建 | `subtitle-processing` | `02_ocr.json` | `03_cards.json` | 长句切分是否合理 |
| S4 | 断句与译文回填 | `arabic-localization` | `03_cards.json` + 译文 TSV | `04_lines.json` | **译文默认必须外部产出**（可选模型补译） |
| S5 | 目标语 TTS | `tts-generation` | `04_lines.json` | `05_tts/*.wav` | 超 tempo 限句过多时 |
| S6 | 伴奏分离 | `audio-separation` | 源视频 | `06_stems/inst.wav` | 人声占比异常时 |
| S7 | 混音 | `audio-mixing` | `05_tts` + `06_stems` | `07_mix.wav` | 听感复核 |
| S8 | 封装 | `video-rendering` | 源视频 + `07_mix.wav` | `output/final_1080x1920.mp4` | — |
| S9 | 质检 | `quality-control` | 全部产物 | `qc_report.json` | 任一闸门 FAIL |

## 执行命令

```bash
# 全跑
python -m pipeline.orchestration.orchestrator /path/to/source.mp4

# 只看计划，不执行
python -m pipeline.orchestration.orchestrator /path/to/source.mp4 --dry-run

# 从 S5 续跑（前面阶段产物已存在时）
python -m pipeline.orchestration.orchestrator /path/to/source.mp4 --from s5

# 只跑质检（改完译文/混音后复核）
python -m pipeline.orchestration.orchestrator /path/to/source.mp4 --only s9
```

## 首次运行的预期停点

第一次跑到 **S4 会停**，并打印类似：

```
[s4] 卡片 118 | 需配音 96 | 就绪 0 | 缺译 96 | 长度比异常 0
[s4] 缺译: C001,C002,C003,...
✘ 停在 s4，修复后 --from s4 续跑
```

这是**设计行为**，不是 bug。默认只认外部译稿（fail-closed）。你需要：

1. 打开 `work/03_cards.json`，取每张卡的 `id` 与源文 `text`
2. 产出目标语译文，写成 `work/04_trans.tsv`（TAB 分隔，两列）：

```
C001	لماذا تطلب من أمي مليونين؟
C002	لأنني الدائن، وأنا أقرر المبلغ.
```

3. 重新 `--from s4`

缺译或长度比越界都会阻塞（除非显式 `--allow-s4-warn`，不推荐——那等于把
不合格的译文放进成品）。

### 让模型补译（可选）

不想手工写译稿时，可以开模型补译，但必须先配 key：

```bash
export DUB_TRANSLATE_API_KEY=...        # 变量名由 LINES["translation"]["api_key_env"] 决定
# config.py: LINES["translation"]["mode"] = "model"
python -m pipeline.orchestration.orchestrator source.mp4 --from s4
```

行为约定：

- 只补**缺译**的句子，已有的译稿不动；结果缓存到 `work/04_trans_model.tsv`，重跑不再计费
- 没配 key 就退出码 2，**一句译文都不产出**——绝不会拿原文顶上
- 模型只回了一部分时，没回的句子仍算缺译，S4 仍然阻塞
- 每句的 `trans_source` 记下是谁给的（`supplied` / `supplied_supp` / `model`），
  `04_lines.json` 和质检报告的 `identity.languages.translation_sources` 里都能查
- 开了这个模式，源文会被发到 `base_url` 指向的接口；涉密素材别开

## 译文长度比：最容易被忽略的硬约束

`ratio = len(译文字符) / len(源文字符)`，边界**先按语言对取，再按目标语言兜底**：

| 语言对 | 边界 | 依据 |
|---|---|---|
| `zh → ar`（默认） | 1.0 ~ 3.2 | 实测（67 句历史作业） |
| `en → ar` | 0.4 ~ 1.0 | 实测 |
| `zh → en` | 2.0 ~ 5.5 | 启发式 |
| `en → zh` | 0.15 ~ 0.5 | 启发式 |
| `ja → ar` | 1.0 ~ 2.4 | 启发式 |
| `es → fr` | 0.8 ~ 1.25 | 启发式 |
| 其他已收录对 | 见 `pipeline/runtime/languages.py` 的 `RATIO_PAIRS` | 多为启发式 |
| 未收录对 | 退回目标语言表（假设源文是汉语） | 启发式 |

- 低于下限：多为漏译或过度缩写，配音会明显短于画面停留
- 高于上限：过度意译，配音塞不进时间窗，S5 会被迫加速到失真

ar 的判据来自实测：合格句的阿语/汉语字符比集中在 1.8~2.6。**其他语言的边界是
按字符密度估的初值**，第一次换语言时先跑一遍看 G08 的分布再定；表里没有的语言
必须自己写 `ratio_min` / `ratio_max`，流水线不会替你猜一个。

同一句译文换目标语言就可能从"合格"变"异常"——这正是长度比必须跟着语言走的原因。

**为什么必须按语言对**：en→ar 这类"源文比译文长"的组合，比值会掉到 1 以下。只按
目标语言（ar 1.0~3.2）判会把合格句全判异常；实测样本 25 个英文字符配 12 个阿语
字符，比值 0.48。未收录的语言对会退回目标语言表，报告的 `ratio_basis` 会写
`target` 提醒你；这时用 `ratio_min` / `ratio_max` 覆盖，依据会标成 `config`。

## 断点续跑的正确姿势

| 情况 | 应从哪个阶段续 |
|---|---|
| 改了译文 | `--from s4` |
| 换了 TTS 声音 | `--from s5` |
| 调了混音参数 | `--from s7` |
| 只改了 crf / preset | `--from s8` |
| 只想复核 | `--only s9` |
| 换了源片 | 从头（S1） |

## 产物清理

`work/` 是中间产物，可随时删；`output/` 是交付物。重跑前若担心旧文件干扰，
删 `work/` 即可——但注意 `work/04_trans.tsv` 是人工产出，**删了就没了**，
建议把它移到仓库外或用 git 管理。

## 失败时的行为约定

1. 阶段退出码 ≠ 0 → 编排器立即停，不跑后续阶段
2. 阶段产出 JSON 过不了 schema → 视为失败（退出码 3）
3. 停在哪一阶段，`work/orchestration_report.json` 有完整记录（含耗时）
4. 修复后用 `--from <该阶段>` 续跑，不要从头重来