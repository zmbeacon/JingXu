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
from .files import Error, atomic_bytes, file_digest, fingerprint, require, under, write


def thumbnail(path, frames):
    pos = max(0, min(frames - 1, frames // 2))
    data = media.ffmpeg("-ss", f"{pos/FPS:.6f}", "-protocol_whitelist", "file,pipe", "-i", path,
                        "-map", "0:v:0", "-frames:v", "1", "-vf",
                        "scale=240:144:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos",
                        "-c:v", "mjpeg", "-threads", "1", "-q:v", "6", "-f", "image2pipe", "-")
    require(data.startswith(b"\xff\xd8") and len(data)<200000, "缩略图无效。", "thumbnail")
    return base64.b64encode(data).decode("ascii")


def proxy(source, dest, frames):
    """Bound remote previews. Text, mark, review files don't contain input paths."""
    media.ffmpeg("-protocol_whitelist",media.PROTOCOLS,"-i",source,
                 "-map","0:v:0","-map","0:a:0","-map_metadata","-1",
                 "-vf","scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                 "-c:v","libx264","-preset","veryfast","-threads","3","-crf","26",
                 "-pix_fmt","yuv420p","-maxrate","460k","-bufsize","920k",
                 "-c:a","aac","-b:a","80k","-movflags","+faststart",dest)
    media.verify(dest,frames)


def render_page(record, local_video=None):
    template = pkgutil.get_data(__package__, "review_page.html")
    require(template is not None, "缺少审片模板。")
    safe = json.dumps(record, ensure_ascii=True, separators=(",",":"),allow_nan=False)
    safe = safe.replace("<",r"\u003c").replace(">",r"\u003e").replace("&",r"\u0026")
    inline = ""
    if local_video and local_video.stat().st_size <= 2*1024**2:
        inline=base64.b64encode(local_video.read_bytes()).decode("ascii")
    text = template.decode("utf8").replace("__JX_SMALL_VIDEO__", inline).replace("__JINGXU_DATA__", safe)
    return text.encode("utf-8")


def make(plan, state, root, files, receipts, scratch):
    """Produce a playable prefix even when production pauses halfway through a project."""
    n = len(files)
    require(n>0 and n==len(receipts), "没有可审片的镜头。")
    timeline = plan["shots"]
    lengths = [shot["frames"] for shot in timeline[:n]]
    frames = sum(lengths)
    rid = fingerprint({"revision":plan["revision"],"kind":state["kind"],
                       "files":[(r["key"],r["file"]["sha256"]) for r in receipts],
                       "ui":VERSION})[:24]
    path = under(root, f"screenings/{rid}")
    path.mkdir(parents=True, exist_ok=True)
    target = under(path,"review.mp4")
    cue_path = under(path,"review.srt")
    page = under(path,"index.html")
    info = under(path,"screening.json")
    record = {"format":"jingxu.screening/1", "id":rid, "version":VERSION,
              "kind":state["kind"], "title":plan["title"], "project":plan["project"],
              "revision":plan["revision"], "frames":plan["frames"], "readyFrames":frames,
              "readyCount":n, "fps":FPS,"aspect":plan["aspect"], "shots":[], "cues":[]}
    for item in plan["subtitles"]:
        if item["start"] < frames:
            record["cues"].append(dict(item,end=min(frames,item["end"])))
    for idx,sc in enumerate(timeline):
        entry={k:sc[k] for k in ("id","start","frames","prompt","mode","join","parent","scene","seed")}
        entry["ready"]=idx<n
        if idx<n:
            entry.update(key=receipts[idx]["key"],thumb=receipts[idx].get("thumb"))
            if not entry["thumb"]:
                entry["thumb"]=thumbnail(files[idx],sc["frames"])
        record["shots"].append(entry)
    source=Path(state["output"]) if state.get("output") and n==len(timeline) else None
    with tempfile.TemporaryDirectory(prefix="view-",dir=scratch) as wd:
        work=Path(wd)
        if not source:
            source=work/"prefix.mp4"
            media.assemble(files,lengths,source,state["size"],[r["media"]["audio"] for r in receipts])
        part = target.with_name(f".{uuid.uuid4().hex[:10]}.mp4")
        try:
            if state["kind"]=="h3":
                light=work/"proxy.mp4"
                proxy(source,light,frames)
                shutil.copyfile(light,part)
            else:
                # Master is immutable. A hard link avoids a second local copy on NTFS.
                try:
                    os.link(source,part)
                except OSError:
                    if source.stat().st_size<=16*1024**2:
                        shutil.copyfile(source,part)
                    else:
                        proxy(source,part,frames)
            if target.exists() and os.path.samefile(part,target):
                part.unlink()
            else:
                os.replace(part,target)
        finally:
            part.unlink(missing_ok=True)
    record["videoBytes"]=target.stat().st_size
    record["videoSHA256"]=file_digest(target)
    if record["cues"]:
        atomic_bytes(cue_path,media.subtitles(record["cues"]))
    write(info,record)
    atomic_bytes(page,render_page(record,target))
    desc={"id":rid,"frames":frames,"ready":n,"complete":n==len(timeline),
          "index":str(page),"video":str(target),"data":str(info),"sha256":record["videoSHA256"],
          "bytes":record["videoBytes"],"data_sha256":file_digest(info),"data_bytes":info.stat().st_size}
    if record["cues"]:
        desc["subtitles"]=str(cue_path)
    return desc
