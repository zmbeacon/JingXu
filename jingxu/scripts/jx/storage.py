"""Read-only accounting under one project's managed folder. No traversal through links."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from .files import require

CATEGORIES = {
    "shots": "可续做的片段",
    "exports": "已剪成片",
    "masters": "后期交付",
    "screenings": "审片文件",
    "downloads": "云端回传",
    "qc": "接缝与质量报告",
    "plans": "制作计划",
    "transfer": "未完成的回传",
    "state": "进度与其他记录",
}


def category(parts):
    if "forecasts" in parts:
        return "plans"
    if any(name.endswith((".part", ".receiving")) for name in parts) or ".transfer" in parts:
        return "transfer"
    for key in ("qc", "shots", "exports", "masters", "screenings", "downloads", "plans"):
        if key in parts:
            return key
    if parts[0] == "cloud" and parts[-1].endswith(".mp4"):
        return "downloads"
    return "state"


def is_link(meta):
    return stat.S_ISLNK(meta.st_mode) or bool(getattr(meta, "st_file_attributes", 0) & 0x400)


def inventory(base):
    base = Path(base)
    count, skipped, total, distinct = 0, 0, 0, 0
    groups, largest, seen = {}, [], set()
    stack = []
    if base.exists():
        require(base.is_dir() and not is_link(base.lstat()), "项目目录不能是链接。", "unsafe_path")
        stack.append(base)
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        meta = entry.stat(follow_symlinks=False)
                        if is_link(meta):
                            skipped += 1
                            continue
                        if stat.S_ISDIR(meta.st_mode):
                            stack.append(path)
                            continue
                        if not stat.S_ISREG(meta.st_mode):
                            skipped += 1
                            continue
                        # Windows DirEntry.stat returns zero file IDs, even for hard links.
                        if not meta.st_ino:
                            meta = path.stat(follow_symlinks=False)
                            if is_link(meta) or not stat.S_ISREG(meta.st_mode):
                                skipped += 1
                                continue
                        rel = path.relative_to(base)
                        size = meta.st_size
                        ident = (meta.st_dev, meta.st_ino) if meta.st_ino else str(rel)
                        if ident not in seen:
                            seen.add(ident)
                            distinct += size
                        name = category(rel.parts)
                        item = groups.setdefault(
                            name, {"type": name, "label": CATEGORIES[name], "bytes": 0, "files": 0}
                        )
                        item["bytes"] += size
                        item["files"] += 1
                        total += size
                        count += 1
                        largest.append((size, str(rel)))
                        largest = sorted(largest, reverse=True)[:8]
                    except OSError:
                        skipped += 1
        except OSError:
            skipped += 1
    volume = base
    while not volume.exists() and volume != volume.parent:
        volume = volume.parent
    return {
        "path": str(base),
        "exists": base.is_dir(),
        "files": count,
        "bytes": total,
        "unique_bytes": distinct,
        "unique_mib": round(distinct / 1024**2, 2),
        "free_mib": round(shutil.disk_usage(volume).free / 1024**2, 2),
        "groups": sorted(groups.values(), key=lambda i: -i["bytes"]),
        "largest": [{"bytes": n, "path": p} for n, p in largest],
        "skipped": skipped,
        "note": "只统计此项目的 .jingxu 输出。已按文件标识合并硬链接，未计算文件系统开销、外部原素材或云盘。未删除文件。",
        "contacted": False,
    }
