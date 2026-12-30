# 架构 / Architecture

## 分层

```
                    ┌──────────────────────────────┐
                    │  pipeline/orchestration      │  编排：顺序、失败即停、schema 闸门
                    │  orchestrator.py + stages.py │
                    └──────────────┬───────────────┘
                                   │ subprocess（隔离崩溃，PYTHONPATH=ROOT）
        ┌──────────────────────────┼──────────────────────────┐
        ▼                          ▼                          ▼
┌───────────────┐        ┌──────────────────┐        ┌────────────────┐
│ skills/ (9)   │        │ pipeline/schemas │        │ work/ output/  │
│ 每阶段一目录   │        │ 5 个 JSON Schema │        │ 中间产物/成片   │
│ SKILL.md+实现 │        └──────────────────┘        └────────────────┘
└───────┬───────┘                 ▲
        │                         │ pipeline/validators 校验产物契约
        ├─────────────────────────┘
        │
        ▼
┌───────────────────────┐
│ pipeline/runtime      │  languages.py  语言对 → OCR 包 / 音色 / 长度比
│ 跨阶段运行时决策       │  providers.py  推理设备选择与记录
└───────────┬───────────┘
            ▲
            │ 共用参数
      ┌─────┴─────┐
      │ config.py │  唯一参数源
      └───────────┘
```

## 四个设计决定及其理由

### 1. 阶段用 subprocess 跑，不用 import 串联
**理由**：分离阶段（numpy FFT）吃内存，TTS 阶段是 async IO，OCR 阶段是 CPU 密集。
放在同一进程里，任何一个的内存峰值或异常退出会拖垮整条流水线，且无法定位到阶段。
subprocess 让每阶段崩溃可隔离、可单独重跑（`--from s5`）、可单独计时。

**代价**：阶段间只能通过文件传递数据（这正是 `work/*.json` 存在的原因），
每个阶段都要做一次 IO。

### 2. 数据契约用 JSON Schema 固化
`s1/s2/s3/s4/s9` 的输出都过 schema 校验。意义不在于"格式好看"，而在于：
- 上游改字段时，下游立刻红，而不是跑到第 7 阶段才出现 KeyError
- 交接给其他人时，契约一目了然
- 校验器自实现（80 行），不引入 jsonschema 依赖，便于无网环境

### 3. 参数全部集中在 config.py
脚本内不出现魔法数字。所有阈值、增益、时间窗、路径都在一处，且每个数值旁
标注来源（实测 / 上游默认 / 经验值）。改参不需要 grep 全仓库。

### 4. 语言与设备在运行时决定，不写死在阶段里
**理由**：同一条流水线要能吃不同语言对，也要在有无 GPU 的机器上都能跑。把
"用哪个 tesseract 包 / 哪个音色 / 哪个长度比边界 / 哪个推理设备"收进
`pipeline/runtime/`，阶段代码只调用解析函数：

- 语言相关的东西由 `LANG` 一个配置项推导，默认 `zh → ar` 与改造前一致
- 表里没有的语言**报错**而不是猜：错边界会悄悄放行不合格译文，错音色会合成
  另一种语言的声音，两种错误都比停下来贵
- 推理设备自动选择，但"实际用了哪个"以会话的 `get_providers()` 为准，写进产物
  和质检报告——报告要能回答"这份是 CPU 跑的还是 GPU 跑的"

**代价**：多了一层间接。换语言时要同时看三张表（OCR 包、音色、长度比边界），
所以三张表放在同一个文件里，每个条目旁标注依据（实测 / 启发式）。

## 数据流

```
source.mp4
   │ s1 probe          → work/01_probe.json        {duration, video, audio}
   │ s2 ocr            → work/02_ocr.json          [{start,end,text,score}]
   │ s3 cards          → work/03_cards.json        {cards[], stats{}}
   │ s4 localize       → work/04_lines.json        [{id,zh,ar,dubtable,ready}]
   │ s5 tts            → work/05_tts/*.wav         + index.json
   │ s6 separate       → work/06_stems/inst.wav    + stats.json（含 provider）
   │ s7 mix            → work/07_mix.wav
   │ s8 render         → output/final_1080x1920.mp4
   └ s9 qc             → output/qc_report.json     {identity{…,languages,runtime}, overall, gates[]}
```

每个箭头旁的文件就是该阶段的"完工证明"：文件在 + schema 过 = 阶段完成。
编排器因此不只信退出码：阶段退出 0 但声明的产物没写出来，整轮判 BLOCKED（退出码 3）。
中途失败时，`--from <阶段>` 从任意点续跑，无需重做全部。

## 技能（skills/）的边界

每个 skill 目录只做一件事，且**不依赖其他 skill 的 Python 代码**——只依赖前序
阶段落盘的文件。这样：

- 想把 MDX 换成 Demucs：只改 `skills/audio-separation/`，其余不动
- 想把 TTS 换成 ElevenLabs：只改 `skills/tts-generation/`，接口仍是"一句一个 wav"
- 想加唇形同步：新增 `skills/lip-sync/`，插在 s8 之前

## 不在架构里的东西（有意排除）

| 排除项 | 原因 |
|---|---|
| 内置机器翻译 | 默认不内置：译文质量决定成品质量，必须外部可控。可选的模型补译要显式开、要配 key、逐句记来源 |
| 字幕烧制 / bidi 重排 / 字形整形 | 本流水线只换音轨。RTL 语言只做"方向标注"，不做画面排版 |
| 字幕渲染 | 替换的是音轨；画面文字属另一条产品线 |
| 数据库 / 服务端 | 这是批处理工具，不是 SaaS；状态就是文件 |
| 任务队列 | 单机顺序跑即可；并发会争抢 CPU 反而更慢 |
| Web UI | 命令行 + JSON 报告足够；UI 只会增加维护面 |