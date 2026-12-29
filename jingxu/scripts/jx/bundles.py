"""Assemble a portable, private review directory. There is no external upload."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from . import FPS, VERSION, media, screening
from .chunks import sha_ok
from .files import atomic_bytes, file_digest, integer, now, read, require, under, write
from .finishing import master_path
from .plan import project_dir
from .production import latest
from .quality import inspect_cut

REQUIRED = {"film.mp4", "index.html", "report.json", "打开说明.txt"}
OPTIONAL = {"film.srt", "previous.mp4", "review.html"}


def add_feedback(sheet, plan, source_kind, master):
    """Permit note-taking on a verified copy without exporting the internal production sheet."""
    base = project_dir(sheet, plan)
    doc, _, original = screening.review_record(base, plan, source_kind)
    require(
        original.get("status") == "complete"
        and doc["readyCount"] == len(plan["shots"])
        and doc["readyFrames"] == plan["frames"]
        and [s["id"] for s in doc["shots"]] == [s["id"] for s in plan["shots"]],
        "交片意见需要同一制作单的完整审片记录。",
        "stale_review",
    )
    digest = file_digest(master)
    if digest != original.get("sha256"):
        finished = latest(under(base, "finish"), plan["revision"])
        require(
            finished.get("status") == "complete"
            and finished.get("sha256") == digest
            and finished.get("recipe", {}).get("video") == original.get("sha256"),
            "所选交付片与审片来源不符，未混用不同版本。",
            "stale_review",
        )
    clean = {
        k: doc[k]
        for k in (
            "format",
            "id",
            "kind",
            "title",
            "project",
            "revision",
            "frames",
            "readyFrames",
            "readyCount",
            "fps",
            "aspect",
        )
    }
    fields = ("id", "scene", "start", "frames", "mode", "join", "parent", "key", "ready", "thumb")
    clean.update(
        version=VERSION,
        cues=plan["subtitles"],
        videoBytes=master.stat().st_size,
        videoSHA256=digest,
        shots=[
            dict(
                {k: s[k] for k in fields},
                prompt="本交付页已隐藏制作提示词。请在下方记录对画面和声音的修改意见。",
            )
            for s in doc["shots"]
        ],
    )
    atomic_bytes(master.parent / "review.html", screening.render_page(clean, filename="film.mp4"))


def verified_copy(source, dest):
    digest = file_digest(source)
    with Path(source).open("rb") as src, Path(dest).open("xb") as out:
        shutil.copyfileobj(src, out, length=2**20)
        out.flush()
        os.fsync(out.fileno())
    require(file_digest(dest) == digest, "本地交付副本校验不符。", "bad_delivery")


def bundle_check(folder):
    """Check consistency against the accompanying local manifest, not authorship."""
    folder = Path(folder)
    require(
        folder.is_dir() and not folder.is_symlink(), "找不到本地交付目录，或路径是链接。", "bad_bundle"
    )
    metadata = under(folder, "delivery.json")
    require(metadata.is_file() and not metadata.is_symlink(), "缺少交付清单。", "bad_bundle")
    data = read(metadata, limit=256000)
    require(
        isinstance(data, dict)
        and data.get("format") == "jingxu.delivery/1"
        and isinstance(data.get("files"), dict),
        "交付清单格式有误。",
        "bad_bundle",
    )
    files = data["files"]
    require(
        REQUIRED <= set(files) <= REQUIRED | OPTIONAL, "交付清单中有缺失或未识别的文件。", "bad_bundle"
    )
    frames = integer(data.get("frames"), 1, 1800 * FPS, "成片帧数")
    amount = metadata.stat().st_size
    for name, record in files.items():
        path = under(folder, name)
        require(
            isinstance(record, dict)
            and path.is_file()
            and not path.is_symlink()
            and path.stat().st_size == record.get("bytes")
            and sha_ok(record.get("sha256"))
            and file_digest(path) == record["sha256"],
            f"交付文件缺失或已变化 {name}。",
            "bad_bundle",
        )
        amount += record["bytes"]
    extras = [
        entry.name
        for entry in folder.iterdir()
        if entry.name not in files and entry.name != "delivery.json"
    ]
    report = read(under(folder, "report.json"), limit=12_000_000)
    require(
        report["frames"] == frames
        and report["sha256"] == files["film.mp4"]["sha256"]
        and report["revision"] == data["revision"]
        and bool(report.get("feedback")) == ("review.html" in files)
        and report.get("compare_sha256") == files.get("previous.mp4", {}).get("sha256"),
        "交付目录中的检查报告与影片不符。",
        "bad_bundle",
    )
    facts = media.verify(under(folder, "film.mp4"), frames, decode=True)
    if "previous.mp4" in files:
        media.verify(under(folder, "previous.mp4"), frames, decode=True)
    return {
        "status": "verified",
        "folder": str(folder.resolve()),
        "files": len(files) + 1,
        "bytes": amount,
        "media": facts,
        "review": report["verdict"],
        "alerts": len(report["alerts"]),
        "extra_files": extras,
        "contacted": False,
        "message": "已核对交付清单和可播放性。其他文件不在检查范围内。此结果不能证明文件来源。",
    }


def export_bundle(
    sheet,
    plan,
    to,
    *,
    kind="finish",
    video=None,
    compare=None,
    small_previous=False,
    local_mib=32,
    review_from=None,
):
    """Only copy playback artifacts. Raw references, prompts and cloud receipts stay private."""
    budget = integer(local_mib, 1, 8192, "本地交付 MiB") * 1024**2
    require(compare or not small_previous, "使用 --small-previous 时还需提供 --compare。")
    dest = Path(to).absolute()
    require(
        not dest.is_symlink() and not dest.exists(),
        "交付目录已存在，请选择一个新的目录。",
        "delivery_conflict",
    )
    primary = master_path(sheet, plan, kind=kind, video=video)
    prior = master_path(sheet, plan, video=compare) if compare else None
    media.verify(primary, plan["frames"])
    if prior:
        media.verify(prior, plan["frames"])
    necessary = primary.stat().st_size
    if prior and not small_previous:
        necessary += prior.stat().st_size
    require(necessary < budget, "指定影片已超过本次本地交付额度。", "local_limit")
    dest.parent.mkdir(parents=True, exist_ok=True)
    require(
        shutil.disk_usage(dest.parent).free > necessary + 64 * 1024**2,
        "本地可用空间不足。",
        "local_limit",
    )
    with tempfile.TemporaryDirectory(prefix="jx-package-", dir=dest.parent) as tmp:
        folder = Path(tmp) / "delivery"
        folder.mkdir()
        master = folder / "film.mp4"
        older = folder / "previous.mp4" if prior else None
        verified_copy(primary, master)
        if prior:
            if small_previous:
                screening.proxy(prior, older, plan["frames"])
            else:
                verified_copy(prior, older)
        if plan["subtitles"]:
            atomic_bytes(folder / "film.srt", media.subtitles(plan["subtitles"]))
        if review_from:
            add_feedback(sheet, plan, review_from, master)
        result = inspect_cut(
            sheet, plan, video=master, compare=older, portable=folder, light=small_previous
        )
        require(result["status"] != "timing_issue", "影片有时间戳异常，请先检查原片。", "bad_timing")
        lines = [
            "镜序 · 本地成片目录",
            "",
            "双击 film.mp4 直接看成片。双击 index.html 看接缝、逐帧核对和回放提示。",
            "网页和影片要放在一起。电脑无须登录 Google 或安装镜序。",
            "质量提示用于人工复核，不会自动修改影片或发起重拍。",
        ]
        if plan["subtitles"]:
            lines.append("film.srt 是同名字幕。如果出现两套字幕，可在播放器中关闭其中一条。")
        if prior:
            lines.append("previous.mp4 是上一版" + ("的轻量对照副本。" if small_previous else "成片。"))
        if review_from:
            lines.append("要标记通过、重拍或写修改意见，请打开 review.html。最后点击导出意见。")
        lines.extend(
            [
                "",
                "该目录未上传。分享前请检查画面、声音、字幕、标题和文件信息是否适合收件人。",
                "delivery.json 是校验清单。可由镜序的 check-bundle 命令检查。",
            ]
        )
        atomic_bytes(folder / "打开说明.txt", ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8"))
        table = {
            p.name: {"bytes": p.stat().st_size, "sha256": file_digest(p)}
            for p in sorted(folder.iterdir())
        }
        summary = {
            "format": "jingxu.delivery/1",
            "version": VERSION,
            "created": now(),
            "revision": plan["revision"],
            "frames": plan["frames"],
            "files": table,
        }
        write(folder / "delivery.json", summary)
        require(
            sum(p.stat().st_size for p in folder.iterdir()) <= budget,
            "包含报告和对照文件的交付目录超出本次额度，原片保留。",
            "local_limit",
        )
        verified = bundle_check(folder)
        require(
            not dest.exists() and not dest.is_symlink(), "交付路径已被其他任务使用。", "delivery_conflict"
        )
        folder.rename(dest)
    return dict(
        verified,
        folder=str(dest),
        video=str(dest / "film.mp4"),
        page=str(dest / "index.html"),
        feedback=str(dest / "review.html") if review_from else None,
        message="交付目录已回读校验。可打开 index.html 审阅或播放 film.mp4。未上传任何文件。",
    )
