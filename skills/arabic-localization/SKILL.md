---
name: arabic-localization
description: 当需要给字幕卡配目标语译文并判断能不能配音时使用：读取 04_trans.tsv 回填译文、标记不可配音句、按目标语言校验译文长度比，缺译或长度比异常时以非零退出阻塞流水线。
---

# 断句与译文回填（S4）

决定每张卡"配不配、配得下配不下"。默认只认外部译稿：译文质量决定成品质量，
流水线不会替你编一句。

目录名 `arabic-localization` 是历史遗留，实际处理任意语言对（`config.LANG`）。

## 输入

`work/03_cards.json` 加译文表 `04_trans.tsv`（`card_id<TAB>目标语译文`，`#` 开头为注释）。
补充译稿 `04_trans_supp.tsv` 会覆盖主表。

## 产出

`work/04_lines.json`：每句含 `id / start / end / dur / zh / ar / dubtable / ratio / ratio_ok / ready`。

- `dubtable`：中文长度够且未命中 `skip_patterns`（免责声明、水印一类不配）
- `ratio`：`len(译文) / len(源文)`（字符数），落在**该目标语言**的 `[min, max]` 内
  才算 `ratio_ok`。`ar` 是 1.0~3.2（实测），`en` 1.5~6.0、`ja` 0.7~2.2 …… 表里
  没有的语言报错要求显式给边界
- `ready`：`dubtable and 译文非空 and ratio_ok` 三者同时成立
- `trans_source`：这句译文是谁给的——`supplied` / `supplied_supp` / `model` / `missing`
- `src_lang` / `tgt_lang` / `dir`：实际语言与书写方向（`zh` / `ar` 两个字段名是历史遗留）

## 可选：让模型补译

`LINES["translation"]["mode"] = "model"` 且配了 `DUB_TRANSLATE_API_KEY` 时，只给
**缺译**的句子补译，结果缓存到 `work/04_trans_model.tsv`。没配 key 就退出码 2，
一句译文都不产出——绝不拿原文顶上。模型只回了一部分时，没回的仍算缺译。

源文会被发到 `base_url` 指向的接口，涉密素材别开这个模式。

## 拒绝什么

缺译或长度比异常时退出码 1，**流水线停在这里等人**。这是设计行为，不是缺陷：`ready` 为假的句子不会进入 S5。

语言配置有问题（未收录的目标语言、ratio 边界只给了一半、`mode=model` 缺 key）时退出码 2。

`--allow-s4-warn` 可以让编排器带警告继续，但它会把缺译带进成片，只在排障时用。

## 跑法

```bash
PYTHONPATH=. python skills/arabic-localization/localize.py
```
