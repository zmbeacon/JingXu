"""Offline technical checks and a cut-by-cut picture/sound review. No scoring of artistic merit."""

from __future__ import annotations

import base64
import json
import math
import os
import re
import statistics
import tempfile
from pathlib import Path
from urllib.parse import quote

from . import FPS, RATE, VERSION, media
from .files import atomic_bytes, exclusive, file_digest, fingerprint, now, require, under, write
from .finishing import master_path
from .plan import project_dir

# Thresholds are reminders for human review. A static title or a silent shot can be intentional.
LIMITS = {
    "black_s": 0.5,
    "freeze_s": 1.5,
    "silence_s": 2,
    "silence_db": -50,
    "jump_db": 12,
    "picture_pct": 12,
    "picture_ratio": 3,
    "near_frames": 2,
}


def clock_audit(path, frames):
    """Inspect decoded presentation times so that reordered B pictures are treated correctly."""
    facts = {}
    for kind, rate, target in (("v", FPS, frames), ("a", RATE, frames * media.SAMPLES)):
        raw = media.call(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                media.PROTOCOLS,
                "-select_streams",
                kind + ":0",
                "-show_entries",
                "frame=best_effort_timestamp_time,nb_samples",
                "-of",
                "compact=p=0:nk=0",
                Path(path).resolve(),
            ]
        )
        seen, errors, first, maximum = 0, 0, None, 0.0
        for m in re.finditer(rb"best_effort_timestamp_time=([^|\s]+)(?:\|nb_samples=([0-9]+))?", raw):
            try:
                stamp = float(m[1])
                delta = abs(stamp - seen / rate) if math.isfinite(stamp) else 9999.0
            except ValueError:
                delta = 9999.0
            if delta > 0.002:
                errors += 1
                if first is None:
                    first = round(seen / rate, 5)
            maximum = max(delta, maximum)
            seen += int(m[2] or 0) if kind == "a" else 1
        require(seen > 0, "无法获取影片的逐帧时间戳。", "bad_timing")
        if abs(seen - target) > (0 if kind == "v" else 1024):
            errors += 1
            if first is None:
                first = round(seen / rate, 5)
        facts["picture" if kind == "v" else "sound"] = {
            "units": seen,
            "off_grid": errors,
            "first_off_grid_s": first,
            "max_offset_ms": round(maximum * 1000, 3),
        }
    return facts


def intervals(log, seconds):
    """Pair start and end markers, including stills and silence that reach EOF."""
    active, found = {}, []

    def keep(name, start, stop):
        start, stop = max(0.0, min(seconds, start)), max(0.0, min(seconds, stop))
        if stop - start >= LIMITS[name + "_s"] - 0.002:
            found.append({"type": name, "start": round(start, 4), "end": round(stop, 4)})

    for line in log.splitlines():
        if not re.match(r"^\[(?:Parsed_)?(?:blackdetect|freezedetect|silencedetect)(?:_\d+)?\s*@", line):
            continue
        for name, event, raw in re.findall(
            r"(black|freeze|silence)_(start|end):\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)", line
        ):
            if event == "start":
                active[name] = float(raw)
            elif name in active:
                keep(name, active.pop(name), float(raw))
    for name, start in active.items():
        keep(name, start, seconds)
    return sorted(found, key=lambda x: (x["start"], x["type"]))


def db_values(path):
    values = []
    with Path(path).open(encoding="utf-8", errors="replace") as src:
        for line in src:
            if line.startswith("lavfi.astats.Overall.RMS_level="):
                value = float(line.split("=", 1)[1])
                values.append(max(-100.0, value) if math.isfinite(value) else -100.0)
    return values


def mean_level(values):
    if not values:
        return None
    return round(10 * math.log10(sum(10 ** (v / 10) for v in values) / len(values)), 1)


def differences(path, expected):
    values = []
    with Path(path).open(encoding="utf-8", errors="replace") as src:
        for line in src:
            if line.startswith("lavfi.scd.mafd="):
                value = float(line.split("=", 1)[1])
                require(0 <= value <= 100, "无效画面差异数据。", "bad_timing")
                values.append(value)
    require(len(values) == expected, "未能核对每帧画面差异。", "bad_timing")
    return values


def picture_change(deltas, n, join):
    """Look for a local discontinuity, not a high absolute speed or an intentional cut."""
    if join not in ("continue", "motion"):
        return None
    w = LIMITS["near_frames"]
    require(n >= w + 7 and len(deltas) - n >= w + 7, "接缝太靠近片头或片尾。", "bad_timing")
    before = deltas[n - w - 6 : n - w]
    after = deltas[n + w + 1 : n + w + 7]
    adjacent = statistics.median(before + after)
    # Guides can leave a held frame right before an abrupt movement.
    peak = max(range(n - w, n + w + 1), key=lambda i: (deltas[i], -abs(n - i)))
    score = deltas[peak]
    return {
        "peak_frame": peak,
        "peak_pct": round(score, 3),
        "adjacent_pct": round(adjacent, 3),
        "review": score >= LIMITS["picture_pct"] and score >= LIMITS["picture_ratio"] * adjacent,
    }


def select_seams(cuts):
    """Use a shallow decision tree. A long ungrouped sum exceeds FFmpeg's parser depth."""
    if not cuts:
        return "eq(n,0)"
    if len(cuts) == 1:
        n = cuts[0]
        return f"between(n,{n - 1},{n})"
    middle = len(cuts) // 2
    left = select_seams(cuts[:middle])
    right = select_seams(cuts[middle:])
    return f"if(lt(n,{cuts[middle] - 1}),{left},{right})"


def scan(path, plan, directory):
    """One decoding pass for thumbnails, quarter-second sound levels and content warnings."""
    directory.mkdir(parents=True, exist_ok=True)
    cuts = [s["start"] for s in plan["shots"][1:]]
    select = select_seams(cuts)
    vf = (
        "scale=288:192:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,"
        f"blackdetect=d={LIMITS['black_s']}:pic_th=0.98:pix_th=0.10,"
        f"freezedetect=n=-52dB:d={LIMITS['freeze_s']},"
        "scdet=t=100,metadata=mode=print:key=lavfi.scd.mafd:file=picture.txt,"
        f"select='{select}'"
    )
    af = (
        f"silencedetect=n={LIMITS['silence_db']}dB:d={LIMITS['silence_s']},volumedetect,"
        f"asetnsamples=n={media.SAMPLES}:p=0,"
        "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
        "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=levels.txt"
    )
    raw = media.ffmpeg(
        "-hide_banner",
        "-nostats",
        "-v",
        "info",
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-i",
        Path(path).resolve(),
        "-map",
        "0:v:0",
        "-vf",
        vf,
        "-fps_mode",
        "passthrough",
        "-c:v",
        "mjpeg",
        "-threads",
        "2",
        "-q:v",
        "4",
        "f%04d.jpg",
        "-map",
        "0:a:0",
        "-af",
        af,
        "-f",
        "null",
        "-",
        cwd=directory,
        log=True,
    )
    log = raw.decode("utf-8", "replace")
    samples = db_values(directory / "levels.txt")
    deltas = differences(directory / "picture.txt", plan["frames"])
    require(len(samples) >= plan["frames"] - 1, "未能核验逐帧音量。", "bad_audio")
    warnings = intervals(log, plan["seconds"])
    levels = {
        key: float(value)
        for key, value in re.findall(r"(mean_volume|max_volume):\s*(-?\d+\.?\d*) dB", log)
    }
    frames = sorted(directory.glob("f????.jpg"))
    require(len(frames) == max(1, 2 * len(cuts)), "接缝图片数量不符，检查时间线。", "missing_seam")
    details = []
    for i, n in enumerate(cuts):
        movement = picture_change(deltas, n, plan["shots"][i + 1]["join"])
        if movement and movement["review"]:
            peak = movement["peak_frame"]
            warnings.append(
                {
                    "type": "picture_jump",
                    "start": round((peak - 1) / FPS, 4),
                    "end": round((peak + 1) / FPS, 4),
                    "cut_frame": n,
                    "peak_frame": peak,
                    "peak_pct": movement["peak_pct"],
                    "adjacent_pct": movement["adjacent_pct"],
                }
            )
        before = mean_level(samples[max(n - 6, 0) : n])
        after = mean_level(samples[n : n + 6])
        if (
            before is not None
            and after is not None
            and max(before, after) > -45
            and abs(before - after) >= LIMITS["jump_db"]
        ):
            warnings.append(
                {"type": "jump", "start": round((n - 6) / FPS, 4), "end": round((n + 6) / FPS, 4)}
            )
        details.append(
            {
                "frame": n,
                "from": plan["shots"][i]["id"],
                "to": plan["shots"][i + 1]["id"],
                "join": plan["shots"][i + 1]["join"],
                "picture_change": movement,
                "before_db": before,
                "after_db": after,
            }
        )
    return {
        "alerts": sorted(warnings, key=lambda x: x["start"]),
        "volume_db": levels,
        "cuts": details,
    }, frames


def relative_url(path, folder):
    try:
        rel = os.path.relpath(Path(path).resolve(), Path(folder).resolve())
        return quote(Path(rel).as_posix(), safe="/-._~")
    except ValueError:
        return Path(path).resolve().as_uri()


def jpeg(path):
    content = Path(path).read_bytes()
    require(content.startswith(b"\xff\xd8") and len(content) < 200000, "接缝缩略图无效。", "bad_image")
    return "data:image/jpeg;base64," + base64.b64encode(content).decode("ascii")


def render_page(data, plan, shots, previous, video_url, older_url):
    payload = {
        "report": data,
        "video": video_url,
        "older": older_url,
        "cues": plan["subtitles"],
        "now": [jpeg(p) for p in shots],
        "then": [jpeg(p) for p in previous],
    }
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    encoded = encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = Path(__file__).with_name("quality_page.html").read_text(encoding="utf-8")
    require(template.count("/*JX_REPORT*/") == 1, "质量页模板缺少数据入口。")
    return template.replace("/*JX_REPORT*/", encoded).encode("utf-8")


def inspect_cut(sheet, plan, *, video=None, kind="import", compare=None, portable=None, light=False):
    primary = master_path(sheet, plan, video=video, kind=kind)
    prior = master_path(sheet, plan, video=compare) if compare else None
    main_info = media.verify(primary, plan["frames"])
    if prior:
        media.verify(prior, plan["frames"])
    recipe = {
        "pipeline": 2,
        "revision": plan["revision"],
        "sha256": file_digest(primary),
        "compare_sha256": file_digest(prior) if prior else None,
        "limits": LIMITS,
    }
    root = under(project_dir(sheet, plan), "qc")
    ident = fingerprint(recipe)[:24]
    dest = under(root, ident)
    if portable:
        dest = Path(portable).resolve()
        require(
            primary.parent == dest
            and (not prior or prior.parent == dest)
            and not any((dest / name).exists() for name in ("index.html", "report.json")),
            "交付模式仅处理新建目录中的本地影片副本。",
            "unsafe_path",
        )
    with exclusive(root), tempfile.TemporaryDirectory(dir=root, prefix="qc-") as temp:
        tmp = Path(temp)
        summary, images = scan(primary, plan, tmp / "now")
        clocks = clock_audit(primary, plan["frames"])
        old, previous = None, []
        if prior:
            old, previous = scan(prior, plan, tmp / "previous")
            old["clock"] = clock_audit(prior, plan["frames"])
            old["light"] = bool(light)
        require(
            file_digest(primary) == recipe["sha256"]
            and (not prior or file_digest(prior) == recipe["compare_sha256"]),
            "影片在检查中发生了改变，请重新核对。",
            "changed_media",
        )
        bad_clock = any(rec["off_grid"] for rec in clocks.values())
        data = {
            "id": ident,
            "project": plan["project"],
            "version": VERSION,
            "title": plan["title"],
            "frames": plan["frames"],
            "seconds": plan["seconds"],
            "fps": FPS,
            "media": main_info,
            "clock": clocks,
            "previous": old,
            "feedback": bool(portable and (dest / "review.html").is_file()),
            "created": now(),
            "contacted": False,
            "verdict": "timing_issue" if bad_clock else ("review" if summary["alerts"] else "checked"),
            **recipe,
            **summary,
        }
        page = under(dest, "index.html")
        report = under(dest, "report.json")
        html = render_page(
            data,
            plan,
            images,
            previous,
            relative_url(primary, dest),
            relative_url(prior, dest) if prior else None,
        )
        atomic_bytes(page, html)
        write(report, data)
        result = {
            "status": data["verdict"],
            "revision": plan["revision"],
            "video": str(primary),
            "cuts": len(data["cuts"]),
            "alerts": len(data["alerts"]),
            "clock": clocks,
            "page": str(page),
            "report": str(report),
            "contacted": False,
            "message": "接缝可逐个回放。接续跳变、黑场、静止、静音和音量突变仅提示复核，未自动重做任何片段。",
        }
        if not portable:
            write(under(root, "latest.json"), result)
        return result
