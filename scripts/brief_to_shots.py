"""Step 3' (brief 入口) · 明确生成指令 -> shots.json。

与 recipe_to_prompt.py 产出**完全同构**的 shots.json，让 generate.py / compose.py 零改动。

两条入口的分工：
  链接入口：fetch -> decompose -> recipe_to_prompt.py  (从原片拆解)
  brief 入口：本脚本                                    (从明确指令起草，跳过下载与拆解)

本脚本只做确定性转换 + 校验，**不创作内容**。分镜内容由 agent 按 SKILL.md
的 brief 模式规则起草（见 references/brief-mode.md），写进 brief.json 或 brief.md，
再由本脚本转成生成参数表。不联网、不花钱、不读原片。

用法：
  python scripts/brief_to_shots.py --job JOB [--brief path/to/brief.json|brief.md]
                                   [--max-shots N] [--template]

省略 --brief 时读 out/JOB/brief.json（agent 起草后写在这里）。
--template 打印一份可复制的 brief.json 模板，不落盘。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import dump_json, job_dir, load_config, mark_done, read_json

TEMPLATE = {
    "_notice": "把每段画面写成一句可直接喂视频模型的 prompt（建议英文）。字幕/花字放 overlay_texts，不要写进 prompt。",
    "source": "manual_brief",
    "source_ref": "",
    "brand": "",
    "own_product": "",
    "ratio": "9:16",
    "do_not_copy": [],
    "narration": "",
    "shots": [
        {
            "prompt": "A confident speaker leaning into camera, warm studio light, direct eye contact",
            "duration": 5,
            "route": "pt_generate",
            "overlay_texts": ["Stop paying for what you don't use"],
            "ref": None,
        }
    ],
}

ALLOWED_ROUTES = {"pt_generate", "code_remake", "reshoot", "skip"}
MIN_DURATION = 4  # pt_video.py 文档：Seedance 最低 4s，2s 会被拒


def srt_ts(sec: float) -> str:
    h, m = int(sec // 3600), int((sec % 3600) // 60)
    s, ms = int(sec % 60), int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(shots: list[dict], jd: Path) -> Path | None:
    """把 overlay_texts 按累计时间轴写成 SRT，落在 compose 能找到的 ref/packaging/。"""
    blocks = []
    n = 0
    for s in shots:
        if not s.get("overlay_texts"):
            continue
        start, end = float(s["start"]), float(s["end"])
        texts = s["overlay_texts"]
        # 同镜多句在该镜时长内均分
        step = (end - start) / len(texts)
        for i, t in enumerate(texts):
            n += 1
            st = start + i * step
            en = st + step
            blocks.append(f"{n}\n{srt_ts(st)} --> {srt_ts(en)}\n{t}\n")
    if not blocks:
        return None
    out = jd / "ref" / "packaging" / "brief.srt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(blocks), encoding="utf-8")
    return out


def parse_md_brief(text: str) -> dict:
    """从 Markdown 表格解析分镜。容忍列顺序变化，只认表头关键字。

    期望表头包含 prompt/画面 与可选 duration/时长、route、overlay/字幕、ref/首帧。
    """
    lines = text.splitlines()
    header: list[str] | None = None
    rows: list[dict] = []
    meta: dict = {}

    for line in lines:
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if header is None:
                header = [c.lower() for c in cells]
                continue
            if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                continue
            row = {}
            for i, key in enumerate(header):
                if i < len(cells):
                    row[key] = cells[i]
            rows.append(row)
        elif ":" in s and not s.startswith("#") and header is None:
            k, v = s.split(":", 1)
            k = k.strip().lstrip("-* ").lower()
            if k in ("source", "source_ref", "brand", "own_product", "ratio", "narration"):
                meta[k] = v.strip().strip("`")

    shots = []
    for r in rows:
        prompt = r.get("prompt") or r.get("画面") or r.get("画面描述") or r.get("description") or ""
        if not prompt:
            continue
        dur_raw = r.get("duration") or r.get("时长") or ""
        try:
            dur = float(re.sub(r"[^0-9.]", "", dur_raw)) if dur_raw else 5.0
        except ValueError:
            dur = 5.0
        overlays = [x.strip() for x in re.split(r"[,;/、]", r.get("overlay") or r.get("字幕") or r.get("overlay_texts") or "") if x.strip()]
        shots.append({
            "prompt": prompt,
            "duration": dur,
            "route": (r.get("route") or "pt_generate").strip(),
            "overlay_texts": overlays,
            "ref": r.get("ref") or r.get("首帧") or None,
        })
    meta["shots"] = shots
    return meta


def to_shot_params(s: dict, idx: int, cfg: dict) -> tuple[dict, list[str]]:
    """把一条 brief 分镜转成 shots.json 的一条；返回 (shot, warnings)。"""
    warns: list[str] = []
    prompt = str(s.get("prompt") or "").strip()
    if not prompt:
        warns.append(f"shot_{idx+1:03d}: prompt 为空，已跳过前先补上")

    try:
        dur = float(s.get("duration") or cfg.get("default_duration", 5))
    except (TypeError, ValueError):
        dur = float(cfg.get("default_duration", 5))
        warns.append(f"shot_{idx+1:03d}: duration 非法，回退 {dur}")
    if dur < MIN_DURATION:
        warns.append(f"shot_{idx+1:03d}: duration={dur} < {MIN_DURATION}s（部分模型会拒），已抬到 {MIN_DURATION}")
        dur = float(MIN_DURATION)
    dur = round(dur, 2)

    route = str(s.get("route") or "pt_generate").strip()
    if route not in ALLOWED_ROUTES:
        warns.append(f"shot_{idx+1:03d}: route={route} 不认识，回退 pt_generate")
        route = "pt_generate"

    overlays = s.get("overlay_texts") or []
    if isinstance(overlays, str):
        overlays = [overlays]
    overlays = [str(x).strip() for x in overlays if str(x).strip()]

    # 字幕不进 prompt：这是硬规则（prompt-mapping.md），在这里强制剥离并警告
    for t in overlays:
        if t in prompt:
            prompt = prompt.replace(t, " ").strip()
            warns.append(f"shot_{idx+1:03d}: 字幕文字 '{t[:24]}' 出现在 prompt 里，已剥离（字幕应只进 overlay_texts）")

    shot = {
        "id": f"shot_{idx+1:03d}",
        "index": idx + 1,
        "start": None,  # 下面按累计时长填充（brief 模式无原片时间线）
        "end": None,
        "duration": dur,
        "route": route,
        "render_type": route,
        "prompt": prompt,
        "overlay_texts": overlays,
        "model": str(s.get("model") or cfg.get("default_model", "wan3.0-video")),
        "resolution": str(s.get("resolution") or cfg.get("default_resolution", "720p")),
        "ratio": str(s.get("ratio") or cfg.get("vertical_ratio", "9:16")),
        "ref": str(s["ref"]) if s.get("ref") else None,
        "_raw": s,
    }
    return shot, warns


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--brief", help="brief 文件（.json / .md）；省略则读 out/JOB/brief.json")
    ap.add_argument("--max-shots", type=int, default=None)
    ap.add_argument("--template", action="store_true", help="打印 brief.json 模板后退出（不落盘）")
    args = ap.parse_args()

    if args.template:
        print(json.dumps(TEMPLATE, ensure_ascii=False, indent=2))
        return 0

    cfg = load_config()
    jd = job_dir(args.job, cfg)
    brief_path = Path(args.brief).expanduser() if args.brief else jd / "brief.json"
    if not brief_path.exists():
        print(f"错误：找不到 brief 文件 {brief_path}", file=sys.stderr)
        print("      先让 agent 起草并写入该文件；或用 --template 看格式。", file=sys.stderr)
        return 2

    text = brief_path.read_text(encoding="utf-8")
    if brief_path.suffix.lower() in (".md", ".markdown", ".txt"):
        brief = parse_md_brief(text)
    else:
        try:
            brief = json.loads(text)
        except json.JSONDecodeError as e:
            print(f"错误：brief.json 不是合法 JSON（{e}）；用 --template 看格式。", file=sys.stderr)
            return 2

    if not isinstance(brief, dict):
        print("错误：brief 顶层必须是对象", file=sys.stderr)
        return 2

    raw_shots = brief.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        print("错误：brief 里没有 shots 数组，或数组为空", file=sys.stderr)
        return 2

    max_shots = args.max_shots or cfg.get("max_shots", 12)
    if len(raw_shots) > max_shots:
        print(f"[warn] 分镜 {len(raw_shots)} 镜超过上限 {max_shots}，只取前 {max_shots} 镜", file=sys.stderr)
        raw_shots = raw_shots[:max_shots]

    shots: list[dict] = []
    warnings: list[str] = []
    for i, s in enumerate(raw_shots):
        if not isinstance(s, dict):
            warnings.append(f"第 {i+1} 项不是对象，已跳过")
            continue
        shot, w = to_shot_params(s, len(shots), cfg)
        warnings += w
        if shot["prompt"]:
            shots.append(shot)

    if not shots:
        print("错误：没有任何有效分镜（prompt 全空）", file=sys.stderr)
        return 2

    # brief 模式无原片时间线：按 duration 累计造一条，供 compose 的 --timeline-trim 与字幕对齐使用
    cursor = 0.0
    for s in shots:
        s["start"] = round(cursor, 2)
        cursor += s["duration"]
        s["end"] = round(cursor, 2)

    result = {
        "_source": str(brief_path),
        "_mode": "brief",
        "_notice": "生成参数由明确指令 brief 起草，非原片拆解。字幕/花字只在 overlay_texts，合成阶段烧录；route=code/reshoot 的镜头不走 PT。",
        "job": args.job,
        "source": brief.get("source", "manual_brief"),
        "source_ref": brief.get("source_ref", ""),
        "brand": brief.get("brand", ""),
        "own_product": brief.get("own_product", ""),
        "ratio": brief.get("ratio", cfg.get("vertical_ratio", "9:16")),
        "do_not_copy": brief.get("do_not_copy", []),
        "narration": brief.get("narration", ""),
        "total_found": len(raw_shots),
        "shots": shots,
    }
    out = jd / "shots.json"
    dump_json(out, result)
    srt = write_srt(shots, jd)
    mark_done(args.job, "brief_to_shots", f"shots={len(shots)}", cfg)

    print(f"[done] 生成参数表：{out}")
    if srt:
        print(f"[done] 字幕（供 compose --burn-subs）：{srt}")
    print(f"       来源：{brief_path.name}（明确指令，跳过下载与拆解）")
    print(f"       纳入 {len(shots)} 镜")
    if warnings:
        print("\n=== 校验提醒（已自动修正的也要复核）===", file=sys.stderr)
        for w in warnings:
            print(f"  - {w}", file=sys.stderr)
    print("\n=== 镜头表摘要（人工确认）===")
    print(f"{'id':<10} {'route':<14} {'dur':>5}  prompt")
    for s in shots:
        p = s["prompt"].replace("\n", " ")[:52]
        print(f"{s['id']:<10} {s['route']:<14} {s['duration']:>5}  {p}")
    n_pt = sum(1 for s in shots if s["route"] == "pt_generate")
    print(f"\n其中走 PT 生成 {n_pt} 镜；code/实拍类 {len(shots) - n_pt} 镜需另行处理。")
    print("确认无误后跑 generate.py；要改直接编辑 shots.json。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
