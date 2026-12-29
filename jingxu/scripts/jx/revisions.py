"""Make non-destructive local edit proposals from a shot list or a matching review."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from .files import integer, known, read, require, safe_id, string, under
from .plan import compile_plan, project_dir

OPINION_FORMAT = "jingxu.review/1"


def checked_review(path, plan, archive):
    doc = read(path, limit=2_000_000)
    known(doc, {"format", "project", "revision", "kind", "id", "decisions", "scope"}, "审片意见")
    require(doc.get("scope", "video") in ("stills", "video"), "未知审片范围。")
    require(
        doc.get("format") == OPINION_FORMAT
        and doc.get("project") == plan["project"]
        and doc.get("revision") == plan["revision"],
        "意见文件与当前制作单不一致。请打开对应版本。",
        "stale_review",
    )
    rid = safe_id(doc.get("id"), "审片版本号")
    kind = doc.get("kind")
    require(kind in ("demo", "import", "h3", "rehearsal"), "审片类型未知。")
    require(archive.is_absolute(), "审片目录必须是绝对路径。")
    index = under(archive, f"{kind}/screenings/{rid}/screening.json")
    require(index.is_file(), "找不到这份意见对应的本地审片记录，请先取回同一版本。", "unknown_review")
    record = read(index, limit=32 * 1024**2)
    require(
        record["revision"] == doc["revision"] and record["kind"] == kind and record["id"] == rid,
        "审片包编号和制作单不一致。",
        "stale_review",
    )
    lookup = {s["id"]: s for s in record["shots"] if s.get("ready")}
    items = doc.get("decisions")
    require(isinstance(items, list) and len(items) <= len(lookup), "审片记录条数不符。")
    accepted = {}
    for item in items:
        known(item, {"id", "key", "verdict", "note"}, "单镜意见")
        sid = string(item.get("id"), "片段编号", 64)
        require(sid in lookup and sid not in accepted, "镜头未完成、重复或不属于这个审片包。")
        require(item.get("key") == lookup[sid]["key"], f"{sid} 的镜头版本已改变。", "stale_review")
        verdict = item.get("verdict")
        require(verdict in ("pass", "retake", "pending"), "未识别审片决定。")
        note = string(item.get("note", ""), "意见", 500, True)
        accepted[sid] = {"verdict": verdict, "note": note}
    return accepted


def affected(plan, targeted):
    linked = set(targeted)
    downstream, stable = [], []
    for shot in plan["shots"]:
        sid = shot["id"]
        if sid not in targeted:
            if shot["parent"] in linked:
                downstream.append(sid)
                linked.add(sid)
            else:
                stable.append(sid)
    return downstream, stable


def revised_path(manifest, revision):
    return manifest.with_name("cut-" + revision + ".json")


def propose(manifest, *, shots=(), review=None, prompt=None, seed=None, write_changes=False):
    """Never start a render. Revisions are sibling JSON sheets so asset paths remain stable."""
    manifest = Path(manifest).resolve()
    data = read(manifest)
    plan = compile_plan(data, manifest.parent)
    archive = project_dir(manifest, plan)
    require(not (review and shots), "请使用审片文件或镜头列表之一。")
    notes = checked_review(review, plan, archive) if review else {}
    targets = [sid for sid, n in notes.items() if n["verdict"] == "retake"] if review else list(shots)
    require(len(targets) == len(set(targets)), "不要重复指定同一镜头。")
    index = {s["id"]: s for s in plan["shots"]}
    require(set(targets).issubset(index), "镜头编号不存在，请用 plan 查看分段编号。")
    require(targets or review, "请选择至少一个重拍镜头。")
    if prompt is not None or seed is not None:
        require(len(targets) == 1, "修改提示词或指定种子时只能选择一段。")
    downstream, kept = affected(plan, targets)
    result = {
        "status": "proposed",
        "project": plan["project"],
        "from": plan["revision"],
        "direct": targets,
        "review_dependent": downstream,
        "preserved": kept,
        "approved_but_dependent": [s for s in downstream if notes.get(s, {}).get("verdict") == "pass"],
        "opinions": notes,
        "review_scope": read(review).get("scope", "video") if review else None,
        "changed": False,
        "contacted": False,
    }
    if not targets:
        result["status"] = "no_retakes"
        return result
    if any(index[s].get("source") for s in targets) or (review and read(review)["kind"] == "import"):
        require(not write_changes, "本地已拍素材无法用种子重拍。请另存制作单修改 source 或 source_in。")
        result["status"] = "manual_recut"
        return result
    revised = copy.deepcopy(data)
    params = revised.setdefault("retakes", {})
    for sid in targets:
        entry = params.setdefault(sid, {})
        entry["seed"] = (
            integer(seed, 0, 2**32 - 1, "seed") if seed is not None else (index[sid]["seed"] + 1) % 2**32
        )
        if prompt is not None:
            entry["prompt"] = string(prompt, "镜头描述")
    compiled = compile_plan(revised, manifest.parent)
    require(plan["revision"] != compiled["revision"], "生成参数没有变化。")
    result["to"] = compiled["revision"]
    if write_changes:
        _save(result, manifest, revised, compiled["revision"])
    return result


def _save(result, manifest, revised, revision):
    path = revised_path(manifest, revision)
    require(not path.is_symlink() and path.resolve().parent == manifest.parent, "不能覆盖链接。")
    if path.exists():
        require(read(path) == revised, "同名文件已有其他内容，保留原件。")
    else:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(revised, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        result["changed"] = True
    result.update(status="saved", manifest=str(path))


def recut(manifest, shot, *, source=None, source_in=0, clear=False, write_changes=False):
    """Replace one portion of a longer local source without splitting its surrounding scene."""
    from . import FPS, media
    from .files import asset
    from .plan import source_stamp

    manifest = Path(manifest).resolve()
    data = read(manifest)
    plan = compile_plan(data, manifest.parent)
    lookup = {s["id"]: s for s in plan["shots"]}
    require(
        shot in lookup and lookup[shot].get("source"),
        "换片只适用于已指定 source 的本地片段，请核对分段编号。",
    )
    original = lookup[shot]
    replacements = data.setdefault("recuts", {})
    if clear:
        require(
            source is None and not source_in and shot in replacements,
            "只能撤销已经存在的换片，撤销时无需指定新素材。",
        )
        del replacements[shot]
        if not replacements:
            del data["recuts"]
    else:
        require(source, "需要指定项目内的替换素材。")
        match = replacements.get(shot, {}).get("match", source_stamp(original))
        replacements[shot] = {"match": match, "source": source, "source_in": source_in}
    new = compile_plan(data, manifest.parent)
    current = next(s for s in new["shots"] if s["id"] == shot)
    require(source_stamp(original) != source_stamp(current), "新素材与切点和原来一致，无需替换。")
    stats = media.probe(asset(manifest.parent, current["source"]), count=False)
    end = current["source_frame"] + current["frames"]
    require(
        stats["seconds"] * FPS >= end - 0.5,
        f"替换素材需要覆盖到第 {end} 帧，实际长度不足。",
        "short_video",
    )
    require(
        new["frames"] == plan["frames"] and new["subtitles"] == plan["subtitles"],
        "换片将影响总时长或字幕，已取消。",
        "bad_timing",
    )
    preserved = [s["id"] for s in new["shots"] if s == lookup[s["id"]]]
    require(len(preserved) == len(plan["shots"]) - 1, "局部替换将影响其他分段，已取消。")

    def detail(segment):
        return {
            "source": segment["source"],
            "source_in": segment["source_frame"] / FPS,
            "start_frame": segment["start"],
            "frames": segment["frames"],
        }

    result = {
        "status": "proposed",
        "project": plan["project"],
        "from": plan["revision"],
        "to": new["revision"],
        "direct": [shot],
        "preserved": preserved,
        "before": detail(original),
        "after": detail(current),
        "changed": False,
        "contacted": False,
    }
    if write_changes:
        _save(result, manifest, data, new["revision"])
    return result
