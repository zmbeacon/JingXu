"""Frame-based production and an immutable media store shared by all providers."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from . import VERSION, media, screening
from .files import (
    Error,
    asset,
    atomic_bytes,
    exclusive,
    file_digest,
    fingerprint,
    now,
    read,
    require,
    under,
    write,
    writer_idle,
)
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

    def __init__(self, plan, clips=None, *, base=None):
        self.size = FORMATS[plan["aspect"]][plan["quality"]]
        self.items = {}
        self.checks = {}
        root = Path(clips).resolve() if clips else None
        sources = {}
        for shot in plan["shots"]:
            sid = shot["id"]
            if shot.get("source"):
                require(base, "需从制作单所在目录读取素材。")
                video = asset(base, shot["source"], "原始视频")
                if video not in sources:
                    sources[video] = media.probe(video, count=False)
                end = shot["source_frame"] + shot["frames"]
                require(
                    sources[video]["seconds"] * plan["fps"] >= end - 0.5,
                    f"{sid} 需要第 {end} 帧，超过原视频时长。",
                    "short_video",
                )
                self.items[sid] = video
                self.checks[sid] = shot["source_sha256"]
                continue
            require(
                root and root.is_dir(),
                f"{sid} 没有 source，请通过 --clips 提供片段目录。",
                "missing_asset",
            )
            found = [
                sid + ext for ext in [".mp4", ".mov", ".mkv", ".webm"] if under(root, sid + ext).is_file()
            ]
            require(
                len(found) == 1, f"{sid} 需要一个同名片段（mp4、mov、mkv 或 webm）。", "missing_asset"
            )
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
        require(
            isinstance(name, str) and name.endswith(ext) and Path(name).name == name, "无效媒资记录。"
        )
        candidate = under(folder, name)
        if (
            item["key"] == key
            and candidate.is_file()
            and item["file"]["bytes"] == candidate.stat().st_size
            and file_digest(candidate) == item["file"]["sha256"]
        ):
            return item
    except (KeyError, TypeError, ValueError, Error):
        pass
    return None


def shot_key(plan, shot, index, provider, previous):
    picture = {k: v for k, v in shot.items() if k != "start"}
    endpoint_fix = provider.kind != "import" and bool(shot["last"] and shot["trim_out"])
    return fingerprint(
        {
            "pipeline": 2 if endpoint_fix else 1,
            "shot": picture,
            "kind": provider.kind,
            "size": list(provider.size),
            "render": provider.identity(shot, index),
            "previous": previous["file"]["sha256"] if previous and shot["parent"] else None,
        }
    )[:24]


def latest(root, revision=None):
    status = under(root, "latest.json")
    current = read(status) if status.is_file() else {}
    if current and (revision is None or revision == current.get("revision")):
        return current
    if revision:
        for folder in ("states", "edits"):
            record = under(root, f"{folder}/{revision}.json")
            if record.is_file():
                value = read(record)
                if value.get("revision") == revision:
                    return value
    message = "该制作单版本没有执行记录。"
    if current:
        message += "同一项目有其他版本，请使用正确的制作单查看。"
    return {"status": "empty", "revision": revision, "message": message}


def local_status(root, kind, revision=None):
    """Interpret the last saved phase after an unclean exit without editing receipts."""
    result = latest(root, revision)
    pending = {
        "running",
        "rendering",
        "recorded",
        "assembling",
        "allocating",
        "uploading",
        "pause_requested",
    }
    if result.get("status") not in pending or kind not in {"demo", "import", "rehearsal", "cloud"}:
        return result
    if not writer_idle(root):
        return result
    # The writer may have finished normally between the first read and the probe.
    recent = latest(root, revision)
    if recent != result:
        return recent
    data = dict(result, last_phase=result["status"], controller="interrupted")
    if kind == "cloud":
        data.update(
            status="unconfirmed",
            message="本机控制已中断，云端可能仍在计费。请先核对本次会话，勿重复开机。",
        )
    else:
        data.update(
            status="interrupted",
            message="本机制作意外中断。用原制作单继续，已经落盘且通过校验的片段可以复用。",
        )
    return data


def request_pause(base, kind, revision=None):
    require(kind in ("demo", "import", "cloud", "rehearsal"), "未知任务类型。")
    root = under(base, kind)
    state = local_status(root, kind)
    require(
        not revision or revision == state.get("revision"),
        "当前活动任务与指定的制作单版本不符。",
        "wrong_revision",
    )
    run_id = state.get("run") or state.get("job")
    require(
        run_id and state.get("status") in ("running", "rendering", "recorded", "uploading", "allocating"),
        "当前没有可暂停的运行批次。",
        "not_active",
    )
    write(under(root, "pause.json"), {"run": run_id, "requested": now()})
    return {
        "status": "pause_requested",
        "run": run_id,
        "message": "已请求在镜头边界暂停，收到暂停回执前请勿关闭控制端。",
    }


def wants_pause(root, run_id):
    marker = under(root, "pause.json")
    return marker.exists() and read(marker).get("run") == run_id


def produce(plan, base, provider, *, limit=None, notify=None, scratch=None, before=None, stopping=None):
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
        state = {
            "version": VERSION,
            "project": plan["project"],
            "revision": rev,
            "kind": kind,
            "size": list(size),
            "run": uuid.uuid4().hex,
            "status": "running",
            "total": total,
            "new": 0,
            "reused": 0,
            "completed": [],
            "started": now(),
            "frames": plan["frames"],
            "fps": plan["fps"],
        }
        if kind in ("demo", "rehearsal"):
            state.update(
                contacted=False,
                model_generated=False,
                media_notice="这是一部离线计时样片。修改动作描述会更新审片文字，编号和时长不变时卡片画面可能完全相同。",
            )
        if kind == "import":
            state.update(contacted=False, model_generated=False)

        def update(status):
            state.update(status=status, updated=now())
            if kind == "h3" and hasattr(provider, "measurements"):
                state["measurements"] = list(provider.measurements)
            write(under(root, "latest.json"), state)
            if status in ("complete", "failed", "paused"):
                write(under(root, f"states/{rev}.json"), state)
            event(
                {
                    k: state[k]
                    for k in (
                        "project",
                        "revision",
                        "kind",
                        "status",
                        "total",
                        "new",
                        "reused",
                        "updated",
                        "current",
                    )
                    if k in state
                }
            )

        files, history = [], []

        def screen():
            if files:
                state["screening"] = screening.make(plan, state, root, files, history, scratch)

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
                    if (
                        (limit is not None and state["new"] >= limit)
                        or wants_pause(root, state["run"])
                        or (stopping and stopping())
                    ):
                        screen()
                        update("paused")
                        return state
                    if before and before(shot) is False:
                        state.update(pause_reason="time_guard", preview_deferred=True)
                        update("paused")
                        return state
                    update("rendering")
                    with tempfile.TemporaryDirectory(dir=scratch, prefix="take-") as td:
                        work = Path(td)
                        source = provider.source(shot, i, files[-1] if previous else None, work)
                        ready = work / "edit.mov"
                        local = kind == "import"
                        stats = media.normalize(
                            source,
                            ready,
                            shot["frames"],
                            size,
                            shot.get("source_frame", 0) if local else shot["trim_in"],
                            allow_silent=local,
                            required_raw=None if local else shot["raw_frames"],
                            keep_end=not local and bool(shot["last"]),
                        )
                        record = publish(ready, folder, key)
                        receipt = {
                            "key": key,
                            "id": sid,
                            "file": record,
                            "media": stats,
                            "kind": kind,
                            "seed": shot["seed"],
                            "created": now(),
                            "thumb": screening.thumbnail(ready, shot["frames"]),
                        }
                        if kind == "rehearsal":
                            receipt["evidence"] = provider.evidence()
                        write(under(folder, key + ".json"), receipt)
                    state["new"] += 1
                files.append(under(folder, receipt["file"]["name"]))
                history.append(receipt)
                state["completed"].append(
                    {"id": sid, "key": key, "file": str(files[-1].relative_to(root))}
                )
                update("recorded")
            state.pop("current", None)
            update("assembling")
            key = fingerprint({"files": [r["file"]["sha256"] for r in history], "edit": 1})[:24]
            folder = under(root, "exports")
            master = existing(folder, key, ".mp4")
            if not master:
                if before and before(None) is False:
                    state.update(pause_reason="time_guard", preview_deferred=True)
                    update("paused")
                    return state
                with tempfile.TemporaryDirectory(dir=scratch, prefix="join-") as td:
                    temp = Path(td) / "delivery.mp4"
                    stats = media.assemble(
                        files,
                        [s["frames"] for s in plan["shots"]],
                        temp,
                        size,
                        [r["media"]["audio"] for r in history],
                    )
                    record = publish(
                        temp, folder, "OFFLINE-TEST" if kind in ("demo", "rehearsal") else "film"
                    )
                    master = {"key": key, "file": record, "media": stats, "kind": kind, "created": now()}
                    write(under(folder, key + ".json"), master)
            state.update(
                output=str(under(folder, master["file"]["name"])),
                sha256=master["file"]["sha256"],
                media=master["media"],
            )
            if plan["subtitles"]:
                srt = under(folder, f"{rev}.srt")
                atomic_bytes(srt, media.subtitles(plan["subtitles"]))
                state["subtitles"] = str(srt)
            screen()
            update("complete")
            write(under(root, f"edits/{rev}.json"), state)
            return state
        except BaseException as exc:
            state["reason"] = getattr(exc, "code", type(exc).__name__)
            update(
                "paused"
                if isinstance(exc, KeyboardInterrupt) or state["reason"] in ("budget", "paused")
                else "failed"
            )
            raise
