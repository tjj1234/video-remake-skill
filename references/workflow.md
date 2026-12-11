# 工作流参考

## 两条入口，一条出口

```
入口 A（链接）：fetch -> decompose -> recipe_to_prompt ┐
                                                       ├-> shots.json -> generate -> compose
入口 B（brief）：brief_to_shots（跳过下载/拆解）       ┘
```

两条入口产出的 `shots.json` 完全同构，`generate` / `compose` 对来源无感。
brief 入口的起草规则见 `brief-mode.md`；链接入口的字段映射见 `prompt-mapping.md`。

## 目录约定

```
out/<job_id>/
├── _preflight.json          预检报告
├── meta.json                来源信息（链接入口）
├── source.mp4               下载的原片（cleanup 时会删；brief 入口无此文件）
├── source*.vtt              字幕（链接入口）
├── brief.json / brief.md    agent 起草的分镜 brief（brief 入口）
├── ref/                     rea-video 拆解产物（链接入口）/ 字幕（brief 入口）
│   ├── breakdown.json       结构化拆解（recipe_to_prompt 的输入）
│   ├── VIDEO.md             给模型读的分层配方
│   ├── report.html          人看的报告
│   ├── packaging/*.srt      成片字幕（含 brief 入口的 brief.srt）
│   └── video/               逐镜首尾帧（链接入口）
├── shots.json               生成参数表（人工卡点在这里）
├── clips/shot_001.mp4 ...   每镜生成结果
├── _generate_results.json   生成汇总
└── final.mp4                成片
```

## 两条入口的步骤

| 步骤 | 链接入口 | brief 入口 |
|---|---|---|
| Step 0 预检 | `preflight.py --job JOB` | `preflight.py --job JOB --brief`（跳过 yt-dlp/rea-video） |
| 入口步骤 | `fetch.py --url/--local` → `decompose.py [--vlm]` → `recipe_to_prompt.py` | agent 写 `brief.json` → `brief_to_shots.py --brief <path>` |
| 卡片 1 需求确认 | 拆解后弹 | 跳过 |
| Step 3 镜头表卡 | 两条都弹，必须确认 | 两条都弹，必须确认（brief 入口这是唯一创作确认点） |
| Step 4~6 生成/合成/字幕 | 完全相同 | 完全相同 |

一键：`pipeline.py --job JOB --url "..."` 或 `--brief <path>`，到镜头表卡停；确认后 `--resume-from generate`。
`--brief` 与 `--url`/`--local` 互斥。`--brief` 时 pipeline 自动给 preflight 传 `--brief`。

## 断点重跑

每步完成都会在 `state.json` 写 `done`，重跑时自动跳过已完成的步骤。
强制重某步：删掉 `state.json` 里对应条目，或直接单跑该脚本。
pipeline 从某步继续：`python scripts/pipeline.py --job JOB --resume-from <step>`（brief 入口用 `brief_to_shots`）。

**部分生成 / 余额不足续跑**（重点）：
- 每镜生成完即落盘 `clips/shot_NNN.mp4`；402 预扣失败归 `QUOTA_FAILED`，generate 退出码 3 停止本批。
- 停止时**不写 generate 的 done 标记**（保证续跑不被跳过），汇总打印已完成 X/Y、缺镜清单、续跑命令。
- 先看已有素材：`compose.py --job JOB --preview` → `preview.mp4`（不写 done、不删原片、不覆盖 final）。
- 充值后续跑：`generate.py --job JOB` → 已有 clip 自动 skip，只补缺镜、不重复扣钱；全镜齐后正常 Step 5。
- 估价（不花钱）：`generate.py --job JOB --estimate`；PT 无余额接口，够不够需用户对照账户余额。

## 各步失败处理

| 步骤 | 常见失败 | 处理 |
|---|---|---|
| preflight | 缺 ffmpeg/yt-dlp/rea-video | 按 `install_hints` 装；brief 入口只缺 ffmpeg 会阻断，缺 yt-dlp/rea-video 不阻断 |
| fetch | 平台反爬 / 签名 URL | 让用户手动下载后 `--local`；或换 yt-dlp cookies；也可提示改走 brief 入口 |
| decompose | VLM 未配 / OCR 依赖冲突 | 不开 `--vlm` 用离线模式；OCR 冲突见 rea-video 文档的 opencv 处理 |
| recipe | breakdown 字段解析不全 | 编辑 shots.json 手工补齐，见 prompt-mapping.md |
| brief_to_shots | brief.json 不是合法 JSON / 没有 shots / prompt 全空 | 按报错修 brief；`--template` 看格式；不联网不花钱 |
| brief_to_shots | duration<4s / route 不认识 / 字幕混进 prompt | 脚本自动修正并警告，看警告是否可接受，必要时改 brief 重跑 |
| generate | 模型 no permission / 超时 | models --json 查可用模型；换 -m；失败镜头用 --only 单跑 |
| generate | 402 预扣失败 / 余额不足 | **停止本批**（exit 3）；先 `--preview` 看已有素材，充值后重跑只补缺镜 |
| compose | 字幕路径 / 尺寸不一致 | compose 已做归一化；字幕找不到会 warn 但不中断；brief 入口字幕在 `ref/packaging/brief.srt` |
| compose | 只生成了部分镜头 | `--preview` 合成 preview.mp4（不写 done、不删原片）；全镜齐再正式合成 |

## VLM 说明（仅链接入口）

平台下载的是重压缩视频，rea-video 官方明确：原始文件上 tools-only 离线就准，
重压缩源要加 VLM（Gemini / Doubao 等 OpenAI 兼容多模态）才准。
配法：`config.json` 的 `vlm.base_url` / `vlm.model`，环境变量放 Key（`api_key_env` 指定名字），
然后 `decompose.py --vlm`。VLM 全挂时 rea-video 不中断，报告会标注"等同未开"。

brief 入口不跑 decompose，**不涉及 VLM**，也不会烧 chat token——这是它省钱的地方。

## 合规

见 `compliance.md`。默认：`keep_source=false` 时合成后删原片；只学结构，全 AI 重生成。
brief 入口没有原片，但同样遵守「只学结构不搬素材」——分镜只描述画面结构，不复刻具体人物/品牌标识。
