"""Local-only readiness test, deliberately small enough for a low-powered machine."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from . import FPS, media
from .files import Error, require


def capabilities():
    found = media.binaries()
    versions = {}
    for name, path in found.items():
        head = media.call([path, "-version"], timeout=8).decode("utf-8", "replace").splitlines()
        versions[name] = head[0][:150] if head else "unknown"
    # Check groups separately so an older lightweight build can still plan a film.
    groups = {
        "edit": {
            "scale",
            "pad",
            "fps",
            "trim",
            "atrim",
            "aresample",
            "select",
            "tpad",
            "atempo",
            "aformat",
            "apad",
            "format",
            "setpts",
            "asetpts",
            "setsar",
        },
        "test_slate": {"overlay", "color", "anullsrc"},
        "narration": {
            "adelay",
            "amix",
            "sidechaincompress",
            "alimiter",
            "volume",
            "asplit",
            "amultiply",
            "pan",
        },
        "quality": {
            "astats",
            "ametadata",
            "blackdetect",
            "scdet",
            "metadata",
            "freezedetect",
            "silencedetect",
            "asetnsamples",
            "volumedetect",
        },
    }
    available = {}
    for operation in ("filters", "encoders"):
        text = media.call([found["ffmpeg"], "-hide_banner", "-" + operation], timeout=15).decode(
            "utf-8", "replace"
        )
        available[operation] = set(re.findall(r"^\s*[A-Z.]{2,8}\s+([a-zA-Z0-9_]+)\b", text, re.M))
    missing = {name: sorted(needs - available["filters"]) for name, needs in groups.items()}
    missing["encoding"] = sorted(
        {"libx264", "aac", "alac", "mjpeg", "mov_text", "pcm_s16le"} - available["encoders"]
    )
    return {"versions": versions, "missing": {k: v for k, v in missing.items() if v}}


def local_test():
    from .slate import slate
    from .quality import scan, clock_audit

    record = {"contacted": False, "passed": False, "uses_temporary_files": True, "cloud_tested": False}
    try:
        info = capabilities()
        record.update(info)
        require(
            not info["missing"],
            "FFmpeg 缺少部分功能。可先使用 plan 检查纯文字制作单。",
            "missing_media_features",
        )
        with tempfile.TemporaryDirectory(prefix="jingxu-local-") as tmp:
            root = Path(tmp)
            source = root / "card.mp4"
            edited = root / "piece.mov"
            target = root / "join" / "film.mp4"
            slate(source, (320, 180), 1, FPS, FPS)
            media.normalize(source, edited, FPS, (320, 180), required_raw=FPS)
            stats = media.assemble([edited, edited], [FPS, FPS], target, (320, 180))
            plan = {
                "shots": [
                    {"id": "a", "start": 0, "join": "cut"},
                    {"id": "b", "start": FPS, "join": "cut"},
                ],
                "seconds": 2,
                "frames": FPS * 2,
            }
            _, pictures = scan(target, plan, root / "qc")
            timing = clock_audit(target, FPS * 2)
            require(
                len(pictures) == 2 and not any(s["off_grid"] for s in timing.values()),
                "本地测试片未通过时间检查。",
                "bad_timing",
            )
            record.update(
                passed=True,
                frames=stats["frames"],
                seconds=stats["seconds"],
                cut_images=len(pictures),
                note="已在临时目录完成计时卡、拼接、完整解码和接缝检查。未加载模型。",
            )
    except (Error, OSError, ValueError) as exc:
        record["problem"] = {"code": getattr(exc, "code", "media_error"), "message": str(exc)[:420]}
    return record
