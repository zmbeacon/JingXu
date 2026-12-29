"""Frame-based production and an immutable media store shared by all providers."""
from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from . import VERSION, media
from .files import (Error, asset, atomic_bytes, exclusive, file_digest, fingerprint,
                    now, read, require, under, write)
from .plan import FORMATS
from .slate import slate


class Cards:
    kind = "demo"
    sizes = {"landscape": (640, 360), "portrait": (360, 640), "square": (480, 480)}

    def __init__(self, plan):
        self.size = self.sizes[plan["aspect"]]

    def identity(self, shot, index):
        return {"card": index}

    def source(self, shot, index, previous, work):
        path = work / "offline-test.mp4"
        slate(path, self.size, index, shot["raw_frames"], shot["frames"])
        return path


class Clips:
    """Conform a directory of existing videos without contacting any service."""
    kind = "import"

    def __init__(self, plan, clips):
        self.size = FORMATS[plan["aspect"]][plan["quality"]]
        self.items = {}
        self.checks = {}
        root = Path(clips).resolve()
        require(root.is_dir(), "缺少素材目录。", "missing_asset")
        for shot in plan["shots"]:
            sid = shot["id"]
            found = [sid + ext for ext in [".mp4", ".mov", ".mkv", ".webm"]
                     if under(root, sid + ext).is_file()]
            require(len(found) == 1, f"{sid} 需要一个同名片段（mp4、mov、mkv 或 webm）。", "missing_asset")
            self.items[sid] = asset(root, found[0], "待剪片段")
            self.checks[sid] = file_digest(self.items[sid])

    def identity(self, shot, index):
        return {"input_sha256": self.checks[shot["id"]]}

    def source(self, shot, index, previous, work):
        return self.items[shot["id"]]


def publish(src, folder, stem):
    """Publish a complete new file, then read it back. Keep all earlier versions."""
    folder.mkdir(parents=True, exist_ok=True)
    digest = file_digest(src)
    size = src.stat().st_size
    name = f"{stem}-{digest[:16]}{src.suffix}"
    dest = under(folder, name)
    if dest.is_file() and file_digest(dest) != digest:
        dest = under(folder, f"{stem}-{digest[:16]}-{uuid.uuid4().hex[:8]}{src.suffix}")
    if not dest.exists():
        temp = dest.with_name(f".{uuid.uuid4().hex}.part")
        try:
            with open(src, "rb") as source, temp.open("xb") as target:
                shutil.copyfileobj(source, target, length=2**20)
                target.flush()
                os.fsync(target.fileno())
            require(temp.stat().st_size == size, "保存结果时文件不完整。", "storage_error")
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
    require(file_digest(dest) == digest, "文件回读校验不一致。", "storage_error")
    return {"name": dest.name, "bytes": size, "sha256": digest}


def existing(folder, key, ext):
    marker = under(folder, key + ".json")
    if not marker.is_file():
        return None
    try:
        item = read(marker)
        name = item["file"]["name"]
        require(isinstance(name, str) and name.endswith(ext) and Path(name).name == name, "无效媒资记录。")
        candidate = under(folder, name)
        if (item["key"] == key and candidate.is_file() and
                item["file"]["bytes"] == candidate.stat().st_size and
                file_digest(candidate) == item["file"]["sha256"]):
            return item
    except (KeyError, TypeError, ValueError, Error):
        pass
    return None


def shot_key(plan, shot, index, provider, previous):
    picture = {k: v for k, v in shot.items() if k != "start"}
    return fingerprint({
        "pipeline": 1, "shot": picture, "kind": provider.kind, "size": list(provider.size),
        "render": provider.identity(shot, index),
        "previous": previous["file"]["sha256"] if previous and shot["parent"] else None,
    })[:24]


def latest(root):
    status = under(root, "latest.json")
    if status.is_file():
        return read(status)
    return {"status": "empty", "message": "尚未运行。"}


def produce(plan, base, provider, *, limit=None, notify=None, scratch=None, before=None):
    """Process serially. Output is authoritative only once bytes and receipt agree."""
    media.binaries()
    kind, size = provider.kind, provider.size
    root = under(base, kind)
    event = notify or (lambda data: None)
    scratch = Path(scratch or root)
    scratch.mkdir(parents=True, exist_ok=True)
    total = len(plan["shots"])
    with exclusive(root if kind != "h3" else scratch):
        rev = plan["revision"]
        write(under(root, f"plans/{rev}.json"), plan)
        state = {"version": VERSION, "project": plan["project"], "revision": rev, "kind": kind,
                 "status": "running", "total": total, "new": 0, "reused": 0, "completed": [],
                 "started": now(), "frames": plan["frames"], "fps": plan["fps"]}

        def update(status):
            state.update(status=status, updated=now())
            write(under(root, "latest.json"), state)
            event({k: state[k] for k in ("project", "revision", "kind", "status", "total",
                                          "new", "reused", "updated", "current") if k in state})

        files, history = [], []
        try:
            update("running")
            for i, shot in enumerate(plan["shots"], start=1):
                sid = state["current"] = shot["id"]
                previous = history[-1] if shot["parent"] else None
                key = shot_key(plan, shot, i, provider, previous)
                folder = under(root, f"shots/{sid}")
                receipt = existing(folder, key, ".mov")
                if receipt:
                    state["reused"] += 1
                else:
                    if limit is not None and state["new"] >= limit:
                        update("paused")
                        return state
                    if before:
                        before(shot)
                    update("rendering")
                    with tempfile.TemporaryDirectory(dir=scratch, prefix="take-") as td:
                        work = Path(td)
                        source = provider.source(shot, i, files[-1] if previous else None, work)
                        ready = work / "edit.mov"
                        local = kind == "import"
                        stats = media.normalize(source, ready, shot["frames"], size,
                                                0 if local else shot["trim_in"],
                                                allow_silent=local, required_raw=None if local else shot["raw_frames"],
                                                keep_end=not local and bool(shot["last"]))
                        record = publish(ready, folder, key)
                        receipt = {"key": key, "id": sid, "file": record, "media": stats,
                                   "kind": kind, "seed": shot["seed"], "created": now()}
                        write(under(folder, key + ".json"), receipt)
                    state["new"] += 1
                files.append(under(folder, receipt["file"]["name"]))
                history.append(receipt)
                state["completed"].append({"id": sid, "key": key, "file": str(files[-1].relative_to(root))})
                update("recorded")
            state.pop("current", None)
            update("assembling")
            key = fingerprint({"files": [r["file"]["sha256"] for r in history], "edit": 1})[:24]
            folder = under(root, "exports")
            master = existing(folder, key, ".mp4")
            if not master:
                if before:
                    before(None)
                with tempfile.TemporaryDirectory(dir=scratch, prefix="join-") as td:
                    temp = Path(td) / "delivery.mp4"
                    stats = media.assemble(files, [s["frames"] for s in plan["shots"]], temp, size)
                    record = publish(temp, folder, "OFFLINE-TEST" if kind == "demo" else "film")
                    master = {"key": key, "file": record, "media": stats,
                              "kind": kind, "created": now()}
                    write(under(folder, key + ".json"), master)
            state.update(output=str(under(folder, master["file"]["name"])),
                         sha256=master["file"]["sha256"], media=master["media"])
            if plan["subtitles"]:
                srt = under(folder, f"{rev}.srt")
                atomic_bytes(srt, media.subtitles(plan["subtitles"]))
                state["subtitles"] = str(srt)
            update("complete")
            write(under(root, f"edits/{rev}.json"), state)
            return state
        except BaseException as exc:
            state["reason"] = getattr(exc, "code", type(exc).__name__)
            update("paused" if isinstance(exc, KeyboardInterrupt) or state["reason"] == "budget" else "failed")
            raise
