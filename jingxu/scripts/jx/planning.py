"""A self-contained planning sheet. No external assets, network, credential or start controls."""

from __future__ import annotations

import json
from pathlib import Path

from . import VERSION
from .estimates import profile, summary
from .files import atomic_bytes, require
from .graph import files_for
from .plan import FORMATS, cautions, suggestions


def planning_data(plan, projection):
    local = projection["status"] == "local_only"
    shots = []
    for item in plan["shots"]:
        row = {
            k: item[k]
            for k in (
                "id",
                "scene",
                "start",
                "frames",
                "raw_frames",
                "join",
                "parent",
                "mode",
                "prompt",
                "trim_in",
                "trim_out",
            )
        }
        row.update(
            profile=profile(item, plan["canvas"]),
            reference_count=len(item["assets"]),
            guide_frames=item.get("guide_frames", 1 if item["parent"] else 0),
            guide_sound=item.get("guide_sound", False),
            retimed=bool(item["last"] and item["trim_out"]),
            reset=item.get("reset", False),
        )
        shots.append(row)
    return {
        "tool": VERSION,
        "title": plan["title"],
        "revision": plan["revision"],
        "fps": plan["fps"],
        "frames": plan["frames"],
        "canvas": plan["canvas"],
        "format": FORMATS[plan["aspect"]][plan["quality"]],
        "local": local,
        "subtitle_count": len(plan["subtitles"]),
        "file_count": len(plan["files"]),
        "reference_bytes": sum(item["bytes"] for item in plan["files"].values()),
        "weights": 0 if local else sum(row[1] for row in files_for(plan).values()),
        "notices": cautions(plan) + suggestions(plan),
        "shots": shots,
        "forecast": summary(projection),
    }


def board(plan, projection):
    payload = json.dumps(
        planning_data(plan, projection), ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    encoded = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    template = Path(__file__).with_name("plan_page.html").read_text(encoding="utf8")
    require(template.count("/*JX_PLAN*/") == 1, "制作计划页面缺少数据位置。")
    return template.replace("/*JX_PLAN*/", encoded).encode("utf-8")


def save_board(plan, projection, path):
    dest = Path(path).with_suffix(".html")
    require(not dest.is_symlink(), "制作计划页面不能是文件链接。", "unsafe_path")
    atomic_bytes(dest, board(plan, projection))
    return str(dest)
