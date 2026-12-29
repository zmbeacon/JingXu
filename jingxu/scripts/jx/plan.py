"""Compile an agent-authored shot sheet to a deterministic, frame-accurate edit."""

from __future__ import annotations

import math
from pathlib import Path

from . import FPS
from .continuity import anchor_lengths, reference_groups, timed_text, tags_match
from .files import (
    asset,
    file_digest,
    fingerprint,
    integer,
    known,
    number,
    read,
    require,
    safe_id,
    string,
    under,
)

SIZES = {
    "landscape": {"draft": (864, 480), "standard": (1344, 768)},
    "portrait": {"draft": (480, 864), "standard": (768, 1344)},
    "square": {"draft": (640, 640), "standard": (992, 992)},
}
FORMATS = {
    "landscape": {"draft": (864, 486), "standard": (1344, 756)},
    "portrait": {"draft": (486, 864), "standard": (756, 1344)},
    "square": {"draft": (640, 640), "standard": (992, 992)},
}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
ROOT_KEYS = {
    "schema",
    "project",
    "title",
    "aspect",
    "quality",
    "seconds",
    "seed",
    "preferred_seconds",
    "scenes",
    "style",
    "max_chain",
    "retakes",
    "recuts",
    "turbo",
    "windowed",
}
SCENE_KEYS = {
    "id",
    "prompt",
    "seconds",
    "seed",
    "join",
    "first",
    "last",
    "refs",
    "subtitle",
    "source",
    "source_in",
    "anchor",
    "videos",
    "audios",
    "cues",
    "guide_frames",
    "guide_sound",
    "inside",
    "beats",
}


def aligned(frames):
    """ComfyUI H3 uses a grid of 17*k+5. Keep the normal 5s training floor."""
    frames = max(124, frames)
    return frames + (5 - frames) % 17


def split_lengths(total, preferred=12):
    """Use the nearest feasible segment count, keeping all at 10-15s if possible."""
    low = math.ceil(total / (15 * FPS))
    high = max(low, total // (10 * FPS))
    n = min(high, max(low, math.floor(total / (preferred * FPS) + 0.5)))
    return [(i + 1) * total // n - i * total // n for i in range(n)]


def frame_number(seconds, label, minimum=1):
    value = number(seconds, minimum, 1800, label)
    nearest = round(value * FPS)
    require(abs(value * FPS - nearest) < 0.0001, f"{label} 需对应 24 fps 的整数帧。")
    return nearest


def source_in_frame(value):
    seconds = number(value, 0, 86400, "source_in")
    frame = round(seconds * FPS)
    require(abs(frame - seconds * FPS) < 0.0001, "source_in 需按 24 帧每秒指定精确切点。")
    return frame


def image_ref(base, name, catalog):
    require(isinstance(name, str) and name == name.strip(), "图片路径必须是字符串且两端不留空格。")
    if name in catalog:
        require(catalog[name].get("kind", "image") == "image", "同一文件不能混作图片、视频或声音。")
        return name
    p = asset(base, name, "图片")
    require(p.suffix.lower() in IMAGE_SUFFIXES, f"{name} 需为 PNG、JPEG 或 WebP。")
    require(p.stat().st_size <= 20 * 1024**2, f"单张参考图过大 {name}，请先缩小至 20 MiB 以内。")
    with p.open("rb") as src:
        signature = src.read(12)
    sig = {
        ".png": signature.startswith(b"\x89PNG\r\n\x1a\n"),
        ".webp": signature.startswith(b"RIFF") and signature[8:] == b"WEBP",
        ".jpg": signature.startswith(b"\xff\xd8\xff"),
    }
    sig[".jpeg"] = sig[".jpg"]
    require(sig[p.suffix.lower()], f"{name} 格式与文件名不符。")
    catalog[name] = {"bytes": p.stat().st_size, "sha256": file_digest(p)}
    return name


def clip_record(base, name, sources):
    require(isinstance(name, str) and name == name.strip(), "请指定本地视频的相对路径。")
    if name not in sources:
        path = asset(base, name, "剪辑素材")
        require(path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}, "不支持这个本地视频格式。")
        sources[name] = {"bytes": path.stat().st_size, "sha256": file_digest(path)}
    return sources[name]


def source_stamp(shot):
    """Bind a local override to the original portion, even after the surrounding sheet changes."""
    return fingerprint({k: shot[k] for k in ("id", "frames", "source", "source_frame", "source_sha256")})[
        :20
    ]


def compile_plan(data, base):
    known(data, ROOT_KEYS, "制作单")
    schema = integer(data.get("schema"), 1, 3, "schema")
    chain = data.get("max_chain", 3 if schema >= 2 else None)
    turbo, windowed = data.get("turbo", False), data.get("windowed", False)
    require(type(turbo) is bool and type(windowed) is bool, "turbo 和 windowed 只接受布尔值。")
    if chain is not None:
        integer(chain, 1, 150, "max_chain")
    retakes = data.get("retakes", {})
    require(isinstance(retakes, dict), "retakes 应为按分段编号索引的对象。")
    recuts = data.get("recuts", {})
    require(isinstance(recuts, dict), "recuts 必须按分段编号组织。")
    project = safe_id(data.get("project"), "项目编号")
    title = string(data.get("title", project), "标题", 150)
    aspect = data.get("aspect", "landscape")
    quality = data.get("quality", "draft")
    require(isinstance(aspect, str) and aspect in SIZES, "aspect 仅接受 landscape、portrait 或 square。")
    require(quality in ("draft", "standard"), "quality 仅接受 draft 或 standard。")
    seed = integer(data.get("seed", 2026), 0, 2**32 - 1, "seed")
    style = string(data.get("style", ""), "风格要求", 1500, True)
    preferred = integer(data.get("preferred_seconds", 12), 10, 15, "preferred_seconds")
    target = frame_number(data.get("seconds"), "目标时长")
    scenes = data.get("scenes")
    require(isinstance(scenes, list) and 1 <= len(scenes) <= 450, "请给出 1 至 450 个镜头场景。")
    catalog, shots, subtitles, seen, sources = {}, [], [], set(), {}
    cursor = 0
    for scene_index, sc in enumerate(scenes):
        known(sc, SCENE_KEYS, f"第 {scene_index + 1} 个场景")
        label = safe_id(sc.get("id"), "场景编号")
        require(label.lower() not in seen, f"场景编号重复 {label}。")
        seen.add(label.lower())
        prompt = string(sc.get("prompt"), f"{label} 的动作和画面描述")
        length = frame_number(sc.get("seconds"), f"{label} 的秒数")
        require(cursor + length <= 1800 * FPS, "总片长超过 30 分钟。")
        join = sc.get("join", "cut")
        require(
            join in ("cut", "continue", "motion"), f"{label} 的 join 仅支持 cut、continue 或 motion。"
        )
        require(join == "cut" or shots, "首镜没有上一段可续。")
        refs = sc.get("refs", [])
        require(isinstance(refs, list) and len(refs) <= 9, f"{label} 最多 9 张参考图。")
        videos, audios = reference_groups(sc, base, catalog, len(refs))
        referenced = bool(refs or videos or audios)
        inside = sc.get("inside", "cut" if referenced else "continue")
        require(inside in ("cut", "continue", "motion"), "inside 仅支持 cut、continue 或 motion。")
        guide_frames = sc.get("guide_frames", 22)
        require(
            type(guide_frames) is int and guide_frames in (5, 22, 39), "动态引导长度只支持 5、22、39 帧。"
        )
        require(type(sc.get("guide_sound", True)) is bool, "guide_sound 需要 true 或 false。")
        require(
            not (
                referenced
                and ("first" in sc or "last" in sc or join == "continue" or inside == "continue")
            ),
            f"{label} 的 refs 不与首尾帧、接续同时使用。",
        )
        require(not (join != "cut" and "first" in sc), "接续自动取上段末帧或末段，不另指定 first。")
        has_source = "source" in sc
        require(has_source or "source_in" not in sc, "没有 source 时不能指定 source_in。")
        if has_source:
            src = sc["source"]
            clip_record(base, src, sources)
            require(
                not (
                    referenced
                    or any(k in sc for k in ("first", "last", "anchor"))
                    or join == "motion"
                    or inside == "motion"
                ),
                "本地已拍视频不能同时指定 H3 参考图片。",
            )
            offset = source_in_frame(sc.get("source_in", 0))
        if "anchor" in sc:
            require(not referenced, "refs 已提供参考，不再叠加 anchor。")
            image_ref(base, sc["anchor"], catalog)
        for key in ("first", "last"):
            if key in sc:
                image_ref(base, sc[key], catalog)
        for ref in refs:
            image_ref(base, ref, catalog)
        groups = {"Picture": refs, "Video": videos, "Audio": audios}
        tags_match(style + "\n" + prompt, groups, label)
        require(not ("cues" in sc and "subtitle" in sc), f"{label} 不能同时指定 subtitle 和 cues。")
        subtitles.extend(timed_text(sc.get("cues", []), length, cursor, label))
        subtitle = string(sc.get("subtitle", ""), f"{label} 字幕", 800, True)
        if subtitle:
            subtitles.append(
                {"start": cursor, "end": cursor + length, "text": " ".join(subtitle.splitlines())}
            )
        base_seed = integer(
            sc.get("seed", (seed + int(fingerprint(label)[:8], 16)) % 2**32),
            0,
            2**32 - 1,
            f"{label} seed",
        )
        parts = anchor_lengths(
            length,
            split_lengths(length, preferred),
            from_motion=join == "motion",
            inside_motion=inside == "motion",
            overlap=guide_frames,
            chain=chain,
        )
        beats = sc.get("beats")
        if "beats" in sc:
            require(not has_source, "本地已有视频请直接指定 source_in，无需填写 beats。")
            require(
                isinstance(beats, list) and len(beats) == len(parts),
                f"{label} 拆成 {len(parts)} 段，beats 需要为每段分别给一句已确认的动作。",
            )
            beats = [string(line, f"{label}.beats[{idx}]", 1500) for idx, line in enumerate(beats)]
            for line in beats:
                tags_match(line, groups, label)
        scene_start = cursor
        for i, frames in enumerate(parts):
            reset = bool(i > 0 and chain and i % chain == 0 and inside != "cut" and not has_source)
            action = "cut" if has_source or reset else (join if i == 0 else inside)
            prev = action != "cut"
            motion = action == "motion"
            first = (
                sc.get("first") if i == 0 else (sc.get("anchor", sc.get("first")) if not prev else None)
            )
            last = sc.get("last") if i == len(parts) - 1 else None
            name = f"{label}-{i + 1:03d}"
            needed = [v for v in [first, last, *refs, *videos, *audios] if v]
            mode = (
                "clip"
                if has_source
                else "reference"
                if referenced
                else "keyframes"
                if first or last or prev
                else "text"
            )
            # Keep the end target in the edited segment. The first frame is shared at a continuation.
            overlap = guide_frames if motion else int(prev)
            require(
                not motion or shots[-1]["frames"] >= guide_frames,
                f"{name} 上一镜太短，请缩短 guide_frames。",
            )
            raw = frames if has_source else aligned(frames + overlap)
            require(raw <= 362, "片段长度超过模型上限。")
            shot = {
                "id": name,
                "scene": label,
                "start": cursor,
                "frames": frames,
                "raw_frames": raw,
                "trim_in": raw - frames if last and not (first or prev) else overlap,
                "mode": mode,
                "join": action,
                "parent": shots[-1]["id"] if prev else None,
                "first": first,
                "last": last,
                "refs": refs,
                "prompt": "\n".join(x for x in (style, prompt, beats[i] if beats else None) if x),
                "seed": (base_seed + i) % 2**32,
                "assets": {a: catalog[a]["sha256"] for a in needed},
            }
            if reset:
                shot["reset"] = True
            if motion:
                shot.update(guide_frames=guide_frames, guide_sound=sc.get("guide_sound", True))
            if videos or audios:
                shot.update(videos=videos, audios=audios)
            if turbo:
                shot["turbo"] = True
            if windowed:
                shot["windowed"] = True
            if has_source:
                shot.update(
                    source=src,
                    source_frame=offset + cursor - scene_start,
                    source_sha256=sources[src]["sha256"],
                )
            if name in recuts:
                change = recuts[name]
                known(change, {"match", "source", "source_in"}, f"替换片段 {name}")
                require(has_source, "局部换片只用于含 source 的场景。")
                require(
                    change.get("match") == source_stamp(shot),
                    f"{name} 的原素材或切点已改变，请按新版重新换片。",
                    "stale_recut",
                )
                alternative = change.get("source")
                record = clip_record(base, alternative, sources)
                shot.update(
                    source=alternative,
                    source_frame=source_in_frame(change.get("source_in", 0)),
                    source_sha256=record["sha256"],
                )
            if name in retakes:
                ov = retakes[name]
                known(ov, {"seed", "prompt"}, f"重拍 {name}")
                require(ov and not has_source, "已有视频的切点请改 source 或 source_in。")
                if "seed" in ov:
                    shot["seed"] = integer(ov["seed"], 0, 2**32 - 1, f"{name} seed")
                if "prompt" in ov:
                    replacement = string(ov["prompt"], f"{name} 新镜头描述")
                    tags_match(replacement, groups, name)
                    shot["prompt"] = "\n".join(x for x in (style, replacement) if x)
            shots.append(shot)
            cursor += frames
    require(
        cursor == target,
        f"镜头合计 {cursor / FPS:g} 秒，目标 {target / FPS:g} 秒。请修正差额 {(target - cursor) / FPS:g} 秒。",
    )
    require(len(shots) <= 450, "拆分后片段过多，请减少零碎片段。")
    require(
        set(retakes).issubset({s["id"] for s in shots}), "重拍表引用了不存在的片段。请重新核对镜头编号。"
    )
    require(set(recuts).issubset({s["id"] for s in shots}), "换片记录引用了不存在的分段。", "stale_recut")
    require(len(subtitles) <= 7200, "单个项目字幕条数超出 7,200。")
    for index, shot in enumerate(shots):
        if (
            index + 1 < len(shots)
            and shots[index + 1]["parent"] == shot["id"]
            and not shot["first"]
            and shot["join"] == "cut"
        ):
            shot["trim_in"] = shot["raw_frames"] - shot["frames"]
        shot["trim_out"] = shot["raw_frames"] - shot["trim_in"] - shot["frames"]
    plan = {
        "schema": schema,
        "project": project,
        "title": title,
        "aspect": aspect,
        "quality": quality,
        "fps": FPS,
        "frames": target,
        "seconds": target / FPS,
        "canvas": list(SIZES[aspect][quality]),
        "files": catalog,
        "shots": shots,
        "subtitles": subtitles,
    }
    if sources:
        plan["sources"] = sources
    plan["revision"] = fingerprint(plan)[:20]
    return plan


def get_plan(path):
    p = Path(path).resolve()
    return compile_plan(read(p), p.parent)


def project_dir(path, plan):
    return under(Path(path).resolve().parent, Path(".jingxu") / plan["project"])


def estimate(plan, unit_rate=6.73, sec_per_10=370, attempts=1.0, setup_minutes=6):
    unit_rate = number(unit_rate, 0.01, 10000, "每小时费率")
    sec_per_10 = number(sec_per_10, 1, 86400, "10 秒生成工时")
    attempts = number(attempts, 1, 50, "平均生成次数")
    setup_minutes = number(setup_minutes, 0, 1440, "准备时间")
    raw_seconds = sum(s["raw_frames"] for s in plan["shots"] if s["mode"] != "clip") / FPS
    hours = (raw_seconds * sec_per_10 * attempts / 10 + setup_minutes * 60) / 3600 if raw_seconds else 0
    return {
        "raw_seconds": round(raw_seconds, 3),
        "estimated_hours": round(hours, 3),
        "estimated_cu": round(hours * unit_rate, 3),
        "unit_rate": unit_rate,
        "seconds_per_10s": sec_per_10,
        "attempts": attempts,
        "setup_minutes": setup_minutes,
        "basis": "情景估算，仅按生成秒数线性换算。默认参考低分辨率口播样本，不是实际扣费或画质承诺。",
    }


def cautions(plan):
    warnings = []
    unanchored = []
    chain = 0
    for shot in plan["shots"]:
        chain = chain + 1 if shot["parent"] else 1
        if chain == 4:
            warnings.append(f"{shot['id']} 已连续第 4 段，请考虑切换视角或重新给出人物参考。")
        if shot.get("reset") and not shot["first"] and shot["mode"] != "reference":
            unanchored.append(shot["id"])
    if unanchored:
        samples = "、".join(unanchored[:3])
        warnings.append(
            f"{samples} 等 {len(unanchored)} 段重新从提示词开始，无首帧约束。需要固定形象时请补 anchor。"
        )
    if any(s.get("turbo") for s in plan["shots"]):
        warnings.append("加速权重模式需要另行核对授权和画质。当前成本模型未假设其加速倍数。")
    if any(s.get("windowed") for s in plan["shots"]):
        warnings.append("已选择分窗模式以降低峰值显存，画面一致性和速度尚待实际试片。")
    if plan.get("sources"):
        warnings.append("制作单包含本地视频，只走 edit 路径，不向模型服务上传这些文件。")
    return warnings


def suggestions(plan):
    hints = []
    repeated = set()
    prev = None
    for shot in plan["shots"]:
        if (
            prev
            and shot["mode"] != "clip"
            and prev["scene"] == shot["scene"]
            and prev["prompt"] == shot["prompt"]
            and shot["scene"] not in repeated
        ):
            repeated.add(shot["scene"])
            hints.append(f"{shot['scene']} 的多段动作描述相同。需要递进时可按分段数量提供 beats。")
        prev = shot
    return hints
