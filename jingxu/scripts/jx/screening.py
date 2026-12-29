"""Generate a private static review bundle. Rendering it never starts a server."""

from __future__ import annotations

import base64
import json
import os
import pkgutil
from pathlib import Path
import shutil
import tempfile
import uuid

from . import FPS, VERSION, media
from .files import read, atomic_bytes, file_digest, fingerprint, require, under, write


def thumbnail(path, frames):
    pos = max(0, min(frames - 1, frames // 2))
    data = media.ffmpeg(
        "-ss",
        f"{pos / FPS:.6f}",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        path,
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-vf",
        "scale=240:144:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos",
        "-c:v",
        "mjpeg",
        "-threads",
        "1",
        "-q:v",
        "6",
        "-f",
        "image2pipe",
        "-",
    )
    require(data.startswith(b"\xff\xd8") and len(data) < 200000, "缩略图无效。", "thumbnail")
    return base64.b64encode(data).decode("ascii")


def proxy(source, dest, frames):
    """Bound remote previews. Text, mark, review files don't contain input paths."""
    media.ffmpeg(
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-i",
        source,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-vf",
        "scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "3",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-maxrate",
        "460k",
        "-bufsize",
        "920k",
        "-c:a",
        "aac",
        "-b:a",
        "80k",
        "-movflags",
        "+faststart",
        dest,
    )
    media.verify(dest, frames)


def render_page(record, local_video=None, *, stills=False, filename="review.mp4"):
    template = pkgutil.get_data(__package__, "review_page.html")
    if stills:
        require(local_video is None, "静帧页面不需要视频。")
        record = dict(record, stillsOnly=True)
    require(template is not None, "缺少审片模板。")
    safe = json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    safe = safe.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    inline = ""
    if local_video and local_video.stat().st_size <= 2 * 1024**2:
        inline = base64.b64encode(local_video.read_bytes()).decode("ascii")
    require(filename in ("review.mp4", "film.mp4"), "未知播放文件名。")
    text = (
        template.decode("utf8")
        .replace("review.mp4", filename)
        .replace("__JX_SMALL_VIDEO__", inline)
        .replace("__JINGXU_DATA__", safe)
    )
    return text.encode("utf-8")


def review_record(root, plan, kind):
    """Load a checksum-matched copy of this project's full or partial review metadata."""
    from .production import latest

    require(kind in ("demo", "rehearsal", "import", "cloud"), "不支持的审片来源。")
    state = latest(under(root, kind), plan["revision"])
    info = state.get("report", {}) if kind == "cloud" else state
    desc = info.get("screening")
    require(isinstance(desc, dict), "还没有对应的审片记录。", "no_delivery")
    ident = desc.get("id")
    require(
        isinstance(ident, str) and len(ident) == 24 and all(c in "0123456789abcdef" for c in ident),
        "审片编号不合法。",
        "bad_receipt",
    )
    folder_kind = "h3" if kind == "cloud" else kind
    folder = under(root, f"{folder_kind}/screenings/{ident}")
    meta = under(folder, "screening.json")
    require(
        meta.is_file() and file_digest(meta) == desc["data_sha256"],
        "请检查本地审片记录是否完整。",
        "bad_receipt",
    )
    doc = read(meta, limit=32 * 1024**2)
    require(
        doc.get("id") == ident
        and doc.get("kind") == folder_kind
        and doc.get("project") == plan["project"]
        and doc.get("revision") == plan["revision"],
        "审片记录与项目版本不符。",
        "bad_receipt",
    )
    return doc, folder, info


def stills_page(root, plan, kind):
    """Rebuild from a matching local review record. Include no video or external link."""
    doc, folder, _ = review_record(root, plan, kind)
    dest = under(folder, "stills.html")
    atomic_bytes(dest, render_page(doc, stills=True))
    return {
        "status": "stills_only",
        "page": str(dest),
        "ready": doc["readyCount"],
        "bytes": dest.stat().st_size,
        "contacted": False,
        "message": "仅含各段中间帧及审片信息，不能核对连续动作或声音。",
    }


def make(plan, state, root, files, receipts, scratch):
    """Produce a playable prefix even when production pauses halfway through a project."""
    n = len(files)
    require(n > 0 and n == len(receipts), "没有可审片的镜头。")
    timeline = plan["shots"]
    lengths = [shot["frames"] for shot in timeline[:n]]
    frames = sum(lengths)
    rid = fingerprint(
        {
            "revision": plan["revision"],
            "kind": state["kind"],
            "files": [(r["key"], r["file"]["sha256"]) for r in receipts],
            "ui": VERSION,
        }
    )[:24]
    path = under(root, f"screenings/{rid}")
    path.mkdir(parents=True, exist_ok=True)
    target = under(path, "review.mp4")
    cue_path = under(path, "review.srt")
    page = under(path, "index.html")
    info = under(path, "screening.json")
    record = {
        "format": "jingxu.screening/1",
        "id": rid,
        "version": VERSION,
        "kind": state["kind"],
        "title": plan["title"],
        "project": plan["project"],
        "revision": plan["revision"],
        "frames": plan["frames"],
        "readyFrames": frames,
        "readyCount": n,
        "fps": FPS,
        "aspect": plan["aspect"],
        "shots": [],
        "cues": [],
    }
    for item in plan["subtitles"]:
        if item["start"] < frames:
            record["cues"].append(dict(item, end=min(frames, item["end"])))
    for idx, sc in enumerate(timeline):
        entry = {
            k: sc[k]
            for k in ("id", "start", "frames", "prompt", "mode", "join", "parent", "scene", "seed")
        }
        entry["ready"] = idx < n
        if idx < n:
            entry.update(key=receipts[idx]["key"], thumb=receipts[idx].get("thumb"))
            if not entry["thumb"]:
                entry["thumb"] = thumbnail(files[idx], sc["frames"])
        record["shots"].append(entry)
    source = Path(state["output"]) if state.get("output") and n == len(timeline) else None
    with tempfile.TemporaryDirectory(prefix="view-", dir=scratch) as wd:
        work = Path(wd)
        if not source:
            source = work / "prefix.mp4"
            media.assemble(files, lengths, source, state["size"], [r["media"]["audio"] for r in receipts])
        part = target.with_name(f".{uuid.uuid4().hex[:10]}.mp4")
        try:
            if state["kind"] == "h3":
                light = work / "proxy.mp4"
                proxy(source, light, frames)
                shutil.copyfile(light, part)
            else:
                # Master is immutable. A hard link avoids a second local copy on NTFS.
                try:
                    os.link(source, part)
                except OSError:
                    if source.stat().st_size <= 16 * 1024**2:
                        shutil.copyfile(source, part)
                    else:
                        proxy(source, part, frames)
            if target.exists() and os.path.samefile(part, target):
                part.unlink()
            else:
                os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    record["videoBytes"] = target.stat().st_size
    record["videoSHA256"] = file_digest(target)
    if record["cues"]:
        atomic_bytes(cue_path, media.subtitles(record["cues"]))
    write(info, record)
    atomic_bytes(page, render_page(record, target))
    desc = {
        "id": rid,
        "frames": frames,
        "ready": n,
        "complete": n == len(timeline),
        "index": str(page),
        "video": str(target),
        "data": str(info),
        "sha256": record["videoSHA256"],
        "bytes": record["videoBytes"],
        "data_sha256": file_digest(info),
        "data_bytes": info.stat().st_size,
    }
    if record["cues"]:
        desc["subtitles"] = str(cue_path)
    return desc
