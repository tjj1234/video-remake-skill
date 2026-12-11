# Brief 模式：从明确生成指令到分镜表

本文件只在走 **入口 B（brief）** 时读。链接入口不需要。

## 一句话说清分工

**agent 负责创作（写出分镜内容），`brief_to_shots.py` 负责确定性转换（校验 + 填默认值 + 落盘）。**
脚本不会替你想画面，它只把你写好的分镜转成 generate/compose 能吃的 `shots.json`。

## 什么时候走 brief 入口

- 用户给的是文字指令：分镜表、脚本、口述需求、「照这个 brief 做一条」。
- 上游是竞品情报 skill（`competitor-ads-intel`）产出的 `brief.md`：已经拆好 hook / beats / 不要抄，但没有可下载视频。
- 链接下载失败、平台反爬、或拆解成本（VLM chat token）不值得。

用户贴了可下载链接 → 走链接入口，别硬走 brief。

## brief.json schema

跑 `python scripts/brief_to_shots.py --job JOB --template` 拿模板。字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `source` | 否 | `manual_brief` / `ads-intel`，标注来源 |
| `source_ref` | 否 | 证据 URL（竞品情报的镜像页 / 广告库链接） |
| `brand` / `own_product` | 否 | 竞品 / 自己的商品，便于追溯 |
| `ratio` | 否 | 默认读 config 的 `vertical_ratio`（9:16） |
| `do_not_copy` | 否 | 明确不要抄的元素，列表 |
| `narration` | 否 | 英文旁白文案，供 `audio.py --narration-file` 用 |
| `shots` | **是** | 分镜数组，非空 |

每个 shot：

| 字段 | 必填 | 说明 |
|---|---|---|
| `prompt` | **是** | 一句英文画面描述，直接喂视频模型 |
| `duration` | 否 | 秒，≥4；默认读 config 的 `default_duration`（5） |
| `route` | 否 | `pt_generate`（默认）/ `code_remake` / `reshoot` / `skip` |
| `overlay_texts` | 否 | 字幕 / 花字，合成阶段烧录，**不进 prompt** |
| `ref` | 否 | 图生视频首帧路径 / URL |

也接受 Markdown 表格（`.md`）：表头认 `prompt`/`画面`/`画面描述`、`duration`/`时长`、`route`、`overlay`/`字幕`、`ref`/`首帧`；
`source` / `brand` / `narration` 等可写成 `key: value` 行。

## 起草规则（这些是质量关键）

### 1. prompt 用英文、写画面、别写抽象概念

生成模型吃的是视觉描述。中文短句、抽象词（"高级感"、"专业"）生成质量差。

- 差：`专业的科技感画面`
- 好：`A confident speaker leaning into camera, warm studio light, direct eye contact, shallow depth of field`

### 2. 字幕和 prompt 严格分离

hook 首句、价格、CTA 这类**要显示在画面上的文字**放 `overlay_texts`，
**绝不写进 prompt**——否则模型会把文字画进画面，出现乱码或错字。
脚本检测到 prompt 里含 overlay 文本会自动剥离并警告，但最好一开始就写对。

### 3. 时长 ≥ 4s

`pt_video.py` 文档：Seedance 最低 4s，2s 会被拒。脚本会把 <4s 抬到 4s 并警告。
总时长按各镜 duration 累计；目标是 30s 短视频就凑 6 镜 ×5s 或 5 镜 ×6s。

### 4. route 分流

| route | 什么时候用 | 谁执行 |
|---|---|---|
| `pt_generate` | 默认；画面需要 AI 生成 | `generate.py` 调 PT |
| `code_remake` | 代码 / 模板渲染 / 录屏 / MG 动画 | 本 skill 不含，交给 agent 用前端重建 |
| `reshoot` | 实拍 / 影视 / 定格 | 本 skill 不含，用有权素材或自己拍 |
| `skip` | 未识别 | 人工判断 |

只有 `pt_generate` 会花钱。估价卡只算这部分。

### 5. 从竞品情报 brief 起草时的映射

上游 `competitor-ads-intel` 的 `brief.md` 典型字段 → 本 skill 分镜：

| 竞品 brief 字段 | 映射到 |
|---|---|
| `hook` / `hook 类型` | 第 1 镜的画面 prompt（钩子镜头）+ `overlay_texts` 首句 |
| `beats`（有证据的段落名） | 中间各镜的画面 prompt |
| `do_not_copy`（"不要抄"栏） | `do_not_copy` 字段，原样带入 |
| `证据 URL` | `source_ref` |
| `可下载视频 URL` | 有则提示用户走链接入口；无则走 brief 入口 |

**注意**：竞品 brief 的 beats 若写"由 rea-video 拆解"，说明上游没拿到细节——
此时 agent 要基于 hook 和公开信息**合理起草**，并在镜头表卡上明确标注"此镜为起草，非实测"，
不能凭一句 hook 编造完整脚本冒充事实。

### 6. 负结果诚实

任何拿不到的字段（CTR / ROAS / 花费 / 口播全文）不要编。分镜里写"待确认"或直接不写该元素。
这是硬规则，跟链接入口的"不编造指标"一致。

## 门控卡挂接

brief 入口跳过卡片 1（需求确认卡），但**卡片 3（镜头表卡）、卡片 2（成本预估卡）、卡片 4（成片交付卡）照走**。

- 镜头表卡：因为分镜是 agent 现场起草的，这张卡是用户唯一的创作确认点，**必须弹、必须等确认**。
- 成本预估卡：`generate.py --estimate` 只算 `pt_generate` 镜。
- 用户改分镜：改 `brief.json` 后重跑 `brief_to_shots.py`，或直接改 `shots.json`；确认后再 `pipeline.py --resume-from generate`。

## 字幕链路

`brief_to_shots.py` 会把 `overlay_texts` 按累计时间轴写成 `out/JOB/ref/packaging/brief.srt`，
`compose.py --burn-subs` 的 glob 能找到它。

- 若另有英文旁白：跑 `audio.py --job JOB --narration-file <narration.txt>` 生成 `audio/audio_meta.json`，
  再用 `burn_subs.py --auto` 生成句级字幕，`compose.py --music <mixed.m4a>` 铺音轨。
- 无旁白时：`compose.py --burn-subs` 用 brief.srt，够用。
