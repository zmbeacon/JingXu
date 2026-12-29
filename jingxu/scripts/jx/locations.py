"""Resolve local receipt paths after moving a project or switching between Windows and WSL.

Only known generated suffixes may be reattached to the current project's output
directory. In particular, never reinterpret the remote Drive paths in a report.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

from .files import Error, read, require, under

FILM = r"exports/(?:film|OFFLINE-TEST)-[0-9a-f]{16}(?:-[0-9a-f]{8})?\.mp4"
CAPTION = r"exports/[0-9a-f]{20}\.srt"
MASTER = r"masters/[0-9a-f]{24}/film\.(?:mp4|srt)"
REVIEW = r"screenings/[0-9a-f]{24}/(?:index\.html|stills\.html|review\.mp4|screening\.json|review\.srt)"
DOWNLOAD = r"(?:downloads/[0-9a-f]{20}/film-[0-9a-f]{16}|jx-[0-9a-f]{16})\.mp4"


def local_file(base, kind, value, pattern):
    """Parse as text before touching the filesystem, including for foreign drive letters."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        return None
    clean = value.replace("\\", "/")
    anchor = f"/.jingxu/{base.name}/{kind}/"
    at = clean.rfind(anchor)
    if at < 0:
        return None
    relative = clean[at + len(anchor) :]
    if not re.fullmatch(pattern, relative):
        return None
    candidate = under(base, Path(kind) / relative)
    if candidate.is_file() and not candidate.is_symlink():
        return candidate
    return None


def localize(base, kind, state):
    require(isinstance(state, dict), "本地进度格式有误。", "bad_receipt")
    data = copy.deepcopy(state)
    missing = []
    changed = []

    def resolve(item, key, folder, pattern):
        if not item.get(key):
            return
        value = item[key]
        file = local_file(Path(base), folder, value, pattern)
        if file is None:
            missing.append(key)
        elif str(file) != value:
            item[key] = str(file)
            changed.append(key)

    if kind == "cloud":
        resolve(data, "local", "cloud", DOWNLOAD)
        resolve(data, "review", "h3", REVIEW)
    elif kind == "finish":
        resolve(data, "output", kind, MASTER)
        resolve(data, "subtitles", kind, MASTER)
    elif kind in ("demo", "rehearsal", "import"):
        resolve(data, "output", kind, FILM)
        resolve(data, "subtitles", kind, CAPTION)
        review = data.get("screening")
        if isinstance(review, dict):
            for key in ("index", "video", "data", "subtitles"):
                resolve(review, key, kind, REVIEW)
    if missing:
        data["local_files_missing"] = missing
    if changed:
        data["relocated"] = changed
    return data


def cloud_status(base, revision, state):
    """Report the current project separately from the session that supplied a copy.

    Keep cheap status polls read-only. A presence + size check is explicitly not a
    substitute for rechecking bytes in master_path or receive --verify-only.
    """
    from .production import latest

    base = Path(base)
    root = under(base, "cloud")
    data = dict(state)
    recent = latest(root)
    if recent.get("released") is False and recent.get("job") != state.get("job"):
        data["other_unconfirmed_job"] = {
            k: recent.get(k) for k in ("job", "revision", "session", "released")
        }
    require(re.fullmatch("[0-9a-f]{20}", revision), "计划编号无效。")
    locator = under(root, f"downloads/{revision}/local.json")
    if not locator.is_file():
        return data
    try:
        entry = read(locator)
        require(
            isinstance(entry, dict)
            and entry.get("project") == base.name
            and entry.get("revision") == revision
            and entry.get("status") == "complete"
            and isinstance(entry.get("job"), str)
            and re.fullmatch(r"jx-[0-9a-f]{16}", entry["job"])
            and isinstance(entry.get("sha256"), str)
            and re.fullmatch("[0-9a-f]{64}", entry["sha256"]),
            "本地回执不匹配。",
        )
        candidate = local_file(base, "cloud", entry.get("local"), DOWNLOAD)
        size = entry["download"]["size"]
        require(type(size) is int and size > 0, "回传长度无效。")
        item = {
            "job": entry["job"],
            "bytes": size,
            "verified_at": entry.get("verified_at"),
            "sha256": entry["sha256"],
        }
        if candidate is None:
            item["status"] = "missing"
        else:
            require(
                candidate == under(locator.parent, "film-" + entry["sha256"][:16] + ".mp4"),
                "记录路径不匹配。",
            )
            item.update(
                path=str(candidate),
                status="present" if candidate.stat().st_size == size else "changed_size",
            )
        data["local_copy"] = item
    except (OSError, Error, TypeError, KeyError):
        data["local_copy"] = {"status": "invalid_receipt"}
    return data
