"""Constrained, chunked receipt of a specific task's files. No general-purpose remote paths."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from . import media, screening
from .files import Error, atomic_bytes, exclusive, integer, now, read, require, safe_id, under, write

from .chunks import CHUNK_SIZE, proof, receive_file, reuse_ok, verify_index


def validated_source(project, source):
    safe_id(project, "项目编号")
    base = f"/content/drive/MyDrive/JingXu/{project}/h3/"
    require(isinstance(source, str) and source.startswith(base), "回传路径越界。", "bad_delivery")
    rel = source[len(base) :]
    allowed = (
        r"exports/film-[0-9a-f]{16}(?:-[0-9a-f]{8})?\.mp4|"
        r"screenings/[0-9a-f]{24}/(?:screening\.json|review\.mp4)"
    )
    require(re.fullmatch(allowed, rel), "回传文件名异常。", "bad_delivery")
    return source


def piece_script(project, job, remote_file, start, count):
    source = validated_source(project, remote_file)
    require(re.fullmatch(r"jx-[0-9a-f]{16}", job), "传输任务名无效。")
    integer(start, 0, 2**40, "分块起点")
    integer(count, 1, CHUNK_SIZE, "分块长度")
    # Pass only validated ASCII constants, never prompts or local file names.
    meta = {"file": source, "offset": start, "length": count, "out": f"/content/{job}.piece"}
    return (
        "# JINGXU_SLICE "
        + json.dumps(meta, separators=(",", ":"))
        + "\n"
        + f"""from pathlib import Path
with Path({source!r}).open('rb') as jx_input:
    jx_input.seek({start})
    jx_slice = jx_input.read({count})
    if len(jx_slice) != {count}:
        raise RuntimeError('JingXu transfer truncated')
    Path('/content/{job}.piece').write_bytes(jx_slice)
del jx_slice
"""
    )


class Puller:
    def __init__(self, client, job, project, tmp, budget, local_bytes):
        self.client, self.job, self.project = client, job, project
        self.tmp, self.budget, self.available = Path(tmp), budget, local_bytes

    def room(self, size, directory):
        require(
            type(size) is int and size >= 0 and size <= self.available,
            "超出本次本地回传额度。",
            "local_limit",
        )
        require(
            shutil.disk_usage(directory).free > size + 64 * 1024**2, "本地剩余空间不足。", "local_limit"
        )

    def get(self, source, dest, expected, digest, *, blocks=None, progress=None):
        src = validated_source(self.project, source)
        verify_index(expected, digest, blocks)
        dest = Path(dest)
        if reuse_ok(dest, expected, digest):
            return {
                "status": "verified",
                "size": expected,
                "received": 0,
                "reused": expected,
                "chunks": (expected + CHUNK_SIZE - 1) // CHUNK_SIZE,
            }
        dest.parent.mkdir(parents=True, exist_ok=True)
        require(expected <= self.available, "超出本次本地回传额度。", "local_limit")
        chunk = self.tmp / "piece.bin"

        def fetch(start, count):
            remote = src
            for attempt in range(2):
                chunk.unlink(missing_ok=True)
                try:
                    if expected > CHUNK_SIZE:
                        code = self.tmp / "piece.py"
                        code.write_text(
                            piece_script(self.project, self.job, src, start, count), encoding="ascii"
                        )
                        remote = f"/content/{self.job}.piece"
                        self.client(
                            "exec",
                            "-s",
                            self.job,
                            "-f",
                            code,
                            "--timeout",
                            "40",
                            timeout=min(60, self.budget.left(25)),
                        )
                    self.client(
                        "download", "-s", self.job, remote, chunk, timeout=min(90, self.budget.left(20))
                    )
                    require(
                        chunk.is_file() and not chunk.is_symlink() and chunk.stat().st_size == count,
                        "本次分块传输不完整。",
                        "incomplete_chunk",
                    )
                    return chunk.read_bytes()
                except Error as exc:
                    if attempt or exc.code not in {"cloud_cli", "cloud_timeout", "incomplete_chunk"}:
                        raise
                finally:
                    chunk.unlink(missing_ok=True)

        result = receive_file(dest, expected, digest, fetch, blocks=blocks, progress=progress)
        self.available -= expected
        return result

    def get_screen(self, base, plan, info, *, stills_only=False):
        rid = info["id"]
        require(
            isinstance(rid, str) and re.fullmatch("[a-f0-9]{24}", rid), "审片版本号无效。", "bad_delivery"
        )
        directory = under(base, f"h3/screenings/{rid}")
        prefix = f"/content/drive/MyDrive/JingXu/{self.project}/h3/screenings/{rid}/"
        directory.mkdir(parents=True, exist_ok=True)
        integer(info["data_bytes"], 1, 32 * 1024**2, "审片数据字节数")
        verify_index(info["bytes"], info["sha256"], info.get("blocks"))
        metadata = under(directory, "screening.json")
        self.get(
            prefix + "screening.json",
            metadata,
            info["data_bytes"],
            info["data_sha256"],
            blocks=info.get("data_blocks"),
        )
        doc = read(metadata, limit=32 * 1024**2)
        require(
            doc["project"] == self.project
            and doc["kind"] == "h3"
            and doc["id"] == rid
            and doc["revision"] == plan["revision"]
            and doc["videoSHA256"] == info["sha256"]
            and doc["videoBytes"] == info["bytes"]
            and doc["readyFrames"] == info["frames"]
            and [s["id"] for s in doc["shots"]] == [s["id"] for s in plan["shots"]],
            "审片记录与制作单不匹配。",
            "bad_delivery",
        )
        count = integer(doc.get("readyCount"), 1, len(plan["shots"]), "可审阅片段数量")
        require(
            sum(s["frames"] for s in plan["shots"][:count]) == doc["readyFrames"]
            and all(s.get("ready") and isinstance(s.get("thumb"), str) for s in doc["shots"][:count]),
            "审片元数据缺少必要的已完成片段。",
            "bad_delivery",
        )
        video = under(directory, "review.mp4")
        if not stills_only:
            try:
                self.get(
                    prefix + "review.mp4", video, info["bytes"], info["sha256"], blocks=info.get("blocks")
                )
            except Error as exc:
                if exc.code not in ("budget", "local_limit"):
                    raise
                stills_only = True
        if doc.get("cues"):
            atomic_bytes(under(directory, "review.srt"), media.subtitles(doc["cues"]))
        index = under(directory, "stills.html" if stills_only else "index.html")
        # Never run a downloaded HTML page. Build with this installed version's trusted player.
        atomic_bytes(
            index, screening.render_page(doc, None if stills_only else video, stills=stills_only)
        )
        return str(index)


def local_target(root, plan, report):
    verify_index(report["output_bytes"], report["sha256"], report.get("blocks"))
    revision = plan["revision"]
    require(re.fullmatch("[a-f0-9]{20}", revision), "不支持的计划标识。", "bad_delivery")
    stem = report["sha256"][:16]
    return under(root, f"downloads/{revision}/film-{stem}.mp4")


def local_receipt(local, plan, report, details):
    if plan["subtitles"]:
        srt = under(local.parent, local.with_suffix(".srt").name)
        atomic_bytes(srt, media.subtitles(plan["subtitles"]))
    record = {
        "status": "complete",
        "job": report["job"],
        "revision": plan["revision"],
        "project": plan["project"],
        "local": str(local),
        "sha256": report["sha256"],
        "download": details,
        "verified_at": now(),
    }
    write(under(local.parent, "local.json"), record)
    return record


def receive(root, plan, source=None, *, receipt=None, local_mib=32, drive_root=None, verify_only=False):
    """Finish a previously approved download using a user-selected local Drive copy.

    Never start a VM. Never update the most recent session's release marker.
    """
    from .production import latest

    require((source is None) != (drive_root is None), "请指定成片文件或本地可读的云盘根目录，两者选一。")
    cap = integer(local_mib, 1, 8192, "回传 MiB") * 1024**2
    raw = read(receipt) if receipt else latest(root, plan["revision"])
    require(isinstance(raw, dict), "成片回执格式有误。", "bad_receipt")
    report = raw.get("report", raw)
    require(
        isinstance(report, dict)
        and report.get("status") == "complete"
        and report.get("project") == plan["project"]
        and report.get("revision") == plan["revision"]
        and isinstance(report.get("job"), str)
        and re.fullmatch("jx-[0-9a-f]{16}", report["job"]),
        "未找到相符的成片回执。可用 --receipt 指向云盘 jobs 中已取回的作业记录。",
        "bad_receipt",
    )
    require(
        all(k in report for k in ("output_bytes", "sha256")), "成片缺少字节或摘要信息。", "bad_receipt"
    )
    output = local_target(root, plan, report)
    size = report["output_bytes"]
    if drive_root is not None:
        directory = Path(drive_root).resolve()
        require(directory.is_dir(), "找不到指定的本机云盘根目录。", "missing_file")
        remote = validated_source(plan["project"], report.get("output"))
        require("/exports/film-" in remote and remote.endswith(".mp4"), "需要成片回执。", "bad_delivery")
        source = under(directory, remote.removeprefix("/content/drive/MyDrive/"))
    source = Path(source).resolve()
    require(source.is_file() and source.suffix.lower() == ".mp4", "请选择已在本地可读的 MP4 成片。")
    require(source.stat().st_size == size, "选择的成片长度与回执不符。", "bad_delivery")
    if verify_only:
        blocks = proof(source, report["sha256"])
        if report.get("blocks") is not None:
            require(blocks == report["blocks"], "分块数据与成片记录不符。", "bad_delivery")
        info = media.verify(source, plan["frames"], decode=True)
        return {
            "status": "verified_in_place",
            "job": report["job"],
            "project": plan["project"],
            "revision": plan["revision"],
            "checked_source": str(source),
            "media": info,
            "sha256": report["sha256"],
            "filesize": size,
            "copied_bytes": 0,
            "contacted": False,
            "message": "已在原位置核对文件和解码结果。镜序未新建视频副本。同步软件可能另行读入文件。",
        }
    require(size <= cap, "成片超过本次本地空间额度。", "local_limit")
    with exclusive(root), source.open("rb") as src:

        def fetch(start, length):
            src.seek(start)
            return src.read(length)

        result = receive_file(output, size, report["sha256"], fetch, blocks=report.get("blocks"))
        media.verify(output, plan["frames"], decode=True)
        record = local_receipt(output, plan, report, result)
        return dict(record, contacted=False, message="已从指定的本地文件补齐并验证成片，未启动云端作业。")


def deliver(
    client, tmp, root, budget, state, plan, *, fetch=False, preview=True, local_mib=32, stills_only=False
):
    cap = integer(local_mib, 1, 8192, "回传 MiB") * 1024**2
    report = state["report"]
    name = state["job"]
    pull = Puller(client, name, plan["project"], tmp, budget, cap)
    state["delivery_notes"] = []
    # An explicit full-film request takes priority over the optional local review copy.
    if fetch and report["status"] == "complete":
        if report["output_bytes"] <= cap:
            local = local_target(root, plan, report)

            def progress(info):
                state["download"] = dict(info, status="receiving")
                write(under(root, "latest.json"), state)

            try:
                state["download"] = pull.get(
                    report["output"],
                    local,
                    report["output_bytes"],
                    report["sha256"],
                    blocks=report.get("blocks"),
                    progress=progress,
                )
                state["local"] = str(local)
                local_receipt(local, plan, report, state["download"])
            except Error as exc:
                if exc.code not in ("budget", "local_limit"):
                    raise
                state["delivery_notes"].append("时间或本地磁盘不足，保留云端原片。")
        else:
            state["delivery_notes"].append(f"成片超过 {local_mib} MiB 回传限额，保留云端原片。")
    if preview and report.get("screening"):
        try:
            state["review"] = pull.get_screen(
                root.parent, plan, report["screening"], stills_only=stills_only
            )
            state["review_mode"] = "stills" if Path(state["review"]).name == "stills.html" else "video"
            if state["review_mode"] == "stills":
                state["delivery_notes"].append("本地审片仅有中间帧，可看构图。动作和声音还需用影片检查。")
        except Error as exc:
            if exc.code not in ("budget", "local_limit"):
                raise
            state["delivery_notes"].append("预览超过剩余时间或本地额度，请从 Drive 取回审片目录。")
