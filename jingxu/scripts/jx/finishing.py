"""Local-only mastering. Keep the original cut and prepare a new playback version."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from . import FPS, RATE, VERSION, media
from .continuity import SOUND
from .files import (
    Error,
    atomic_bytes,
    exclusive,
    file_digest,
    fingerprint,
    integer,
    now,
    number,
    read,
    require,
    under,
    write,
)
from .plan import project_dir
from .locations import localize
from .sound_edit import hard_cuts, mix_graph, write_envelope
from .production import latest


def master_path(sheet, plan, *, video=None, kind="import"):
    if video:
        path = Path(video).resolve()
        require(path.suffix.lower() in (".mp4", ".mov", ".mkv"), "需指定本地视频文件。")
        require(path.is_file(), "指定的本地成片不存在。")
        return path
    base = project_dir(sheet, plan)
    require(kind in ("demo", "import", "cloud", "finish", "rehearsal"), "未知影片来源。")
    dest = under(base, kind)
    receipt = latest(dest, plan["revision"])
    if kind == "cloud":
        local = under(dest, f"downloads/{plan['revision']}/local.json")
        if local.is_file():
            copy = read(local)
            require(
                copy.get("revision") == plan["revision"] and copy.get("project") == plan["project"],
                "已取回的影片版本与该制作单不一致。",
                "wrong_revision",
            )
            receipt = copy
    prop = "local" if kind == "cloud" else "output"
    receipt = localize(base, kind, receipt)
    require(
        prop not in receipt.get("local_files_missing", []),
        "交付文件已被移动或丢失。请核对项目目录，或使用 --video 选择本地文件。",
        "changed_media",
    )
    require(
        receipt.get("status") == "complete" and receipt.get(prop),
        "没有找到该版本的本地完整影片。可以指定 --video，或先完成该版本剪辑。",
        "no_delivery",
    )
    path = Path(receipt[prop]).resolve()
    require(path.is_relative_to(dest.resolve()) and path.is_file(), "回执中的影片不存在或不属于本项目。")
    match = receipt.get("report", receipt).get("sha256") if kind == "cloud" else receipt.get("sha256")
    require(match and file_digest(path) == match, "成片与回执校验值不符。", "changed_media")
    return path


def audio_length(path, label="旁白"):
    require(
        path.is_file() and path.suffix.lower() in SOUND, f"{label}请提供 WAV、FLAC、MP3 或 M4A 本地文件。"
    )
    meta = json.loads(
        media.call(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                media.PROTOCOLS,
                "-format_whitelist",
                "mov,mp4,m4a,3gp,3g2,mj2,wav,flac,mp3",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=duration:format=duration",
                "-of",
                "json",
                path,
            ]
        )
    )
    require(meta.get("streams"), f"没有可用的{label}音轨。")
    duration = meta["streams"][0].get("duration", meta.get("format", {}).get("duration"))
    try:
        return number(float(duration), 0.01, 1800.05, f"{label}长度")
    except (ValueError, TypeError) as exc:
        raise Error(f"无法读取{label}长度。") from exc


def caption_info(path):
    raw = media.call(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            media.PROTOCOLS,
            "-select_streams",
            "s",
            "-show_entries",
            "stream=codec_name:stream_tags=language",
            "-of",
            "json",
            path,
        ]
    )
    return json.loads(raw).get("streams", [])


def finish(
    sheet,
    plan,
    *,
    video=None,
    kind="import",
    voice=None,
    mode="duck",
    start=0,
    voice_db=0,
    bed_db=-5,
    embed=True,
    ambience=None,
    ambience_db=-14,
    declick_ms=0,
):
    source = master_path(sheet, plan, video=video, kind=kind)
    facts = media.verify(source, plan["frames"])
    voice_db = number(voice_db, -60, 12, "旁白增益")
    bed_db = number(bed_db, -60, 6, "原声增益")
    start = number(start, 0, plan["seconds"], "旁白起点")
    require(abs(start * FPS - round(start * FPS)) < 0.0001, "旁白起点须为整帧。")
    offset = round(start * FPS)
    if voice is not None:
        require(mode in ("duck", "mix", "replace"), "声音模式需为 duck、mix 或 replace。")
        voice = Path(voice).resolve()
        duration = audio_length(voice)
        require(
            duration + start <= plan["seconds"] + 1 / FPS,
            "旁白超过成片时长，请提供更短的录音或调整起点。",
            "voice_overrun",
        )
    else:
        require(not start, "指定旁白起点时还需提供 --voice。")
        require(voice_db == 0 and bed_db == -5 and mode == "duck", "调整混音参数时还需提供 --voice。")
    integer(declick_ms, 0, 50, "切口柔化毫秒")
    cuts = hard_cuts(plan) if declick_ms else []
    ambience_db = number(ambience_db, -60, 6, "环境声增益")
    if ambience is not None:
        ambience = Path(ambience).resolve()
        require(
            audio_length(ambience, "环境声") + 1 / FPS >= plan["seconds"],
            "环境声需要覆盖整片，请提供足够时长的本地录音。不会自行循环。",
            "short_ambience",
        )
    else:
        require(ambience_db == -14, "调整环境声增益时还需提供 --ambience。")
    require(
        mode != "replace" or (not ambience and not declick_ms),
        "replace 模式只保留旁白。请取消环境声和切口柔化，或改用 mix、duck。",
    )
    filtered = bool(voice or ambience or cuts)
    cue_file = media.subtitles(plan["subtitles"]) if plan["subtitles"] else b""
    embedded = bool(cue_file and embed)
    recipe = {
        "stage": 1,
        "video": file_digest(source),
        "revision": plan["revision"],
        "voice": file_digest(voice) if voice else None,
        "offset_frames": offset,
        "mode": mode if voice else "original",
        "voice_db": voice_db,
        "bed_db": bed_db,
        "embedded": embedded,
    }
    if filtered:
        recipe.update(
            stage=2,
            ambience=file_digest(ambience) if ambience else None,
            ambience_db=ambience_db,
            declick_ms=declick_ms,
            softened_cuts=cuts,
        )
    key = fingerprint(recipe)[:24]
    root = under(project_dir(sheet, plan), "finish")
    with exclusive(root):
        folder = under(root, f"masters/{key}")
        folder.mkdir(parents=True, exist_ok=True)
        output = under(folder, "film.mp4")
        srt = under(folder, "film.srt")
        record = under(folder, "receipt.json")
        if record.is_file() and output.is_file():
            current = read(record)
            if (
                current.get("recipe") == recipe
                and current.get("sha256") == file_digest(output)
                and (not cue_file or (srt.is_file() and srt.read_bytes() == cue_file))
            ):
                state = dict(
                    current, reused=True, output=str(output), subtitles=str(srt) if cue_file else None
                )
                write(under(root, "latest.json"), state)
                write(under(root, f"states/{plan['revision']}.json"), state)
                return state
        require(
            not output.exists() and not record.exists(),
            "这一版本的交付文件已被外部更改，已保留原件。请先检查或恢复备份。",
            "changed_media",
        )
        with tempfile.TemporaryDirectory(dir=root, prefix="master-") as temp_name:
            tmp = Path(temp_name)
            target = tmp / "ready.mp4"
            cmd = ["-protocol_whitelist", media.PROTOCOLS, "-i", source]
            index = 1
            ambience_index = envelope_index = None
            for role, path in (("voice", voice), ("ambience", ambience)):
                if path:
                    cmd += [
                        "-protocol_whitelist",
                        media.PROTOCOLS,
                        "-format_whitelist",
                        "mov,mp4,m4a,3gp,3g2,mj2,wav,flac,mp3",
                        "-i",
                        path,
                    ]
                    if role == "ambience":
                        ambience_index = index
                    index += 1
            if cuts:
                control = tmp / "control.wav"
                write_envelope(control, plan["frames"], cuts, declick_ms)
                cmd += ["-protocol_whitelist", media.PROTOCOLS, "-i", control]
                envelope_index = index
                index += 1
            if cue_file:
                atomic_bytes(tmp / "captions.srt", cue_file)
            if embedded:
                cmd += ["-protocol_whitelist", media.PROTOCOLS, "-f", "srt", "-i", tmp / "captions.srt"]
            if filtered:
                cmd += [
                    "-filter_complex",
                    mix_graph(
                        mode,
                        offset,
                        plan["frames"],
                        voice_db,
                        bed_db,
                        voice=bool(voice),
                        ambience=ambience_index,
                        ambience_db=ambience_db,
                        envelope=envelope_index,
                    ),
                ]
            cmd += ["-map", "0:v:0", "-c:v", "copy", "-map_metadata", "-1", "-map_chapters", "-1"]
            if filtered:
                cmd += ["-map", "[mixed]", "-c:a", "aac", "-b:a", "192k", "-ar", str(RATE), "-ac", "2"]
            elif facts["audio"] == "aac":
                cmd += ["-map", "0:a:0", "-c:a", "copy"]
            else:
                cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k"]
            if embedded:
                cmd += [
                    "-map",
                    f"{index}:s:0",
                    "-c:s",
                    "mov_text",
                    "-metadata:s:s:0",
                    "language=zho",
                    "-disposition:s:0",
                    "default",
                ]
            media.ffmpeg(*cmd, "-movflags", "+faststart", target)
            verified = media.verify(target, plan["frames"], decode=True)
            require(
                file_digest(source) == recipe["video"]
                and (not voice or file_digest(voice) == recipe["voice"])
                and (not ambience or file_digest(ambience) == recipe["ambience"]),
                "处理期间源文件已变化，已保留旧版。",
                "changed_media",
            )
            streams = caption_info(target)
            if embedded:
                require(
                    len(streams) == 1 and streams[0]["codec_name"] == "mov_text",
                    "字幕封装未通过。",
                    "subtitle_error",
                )
            if cue_file:
                atomic_bytes(srt, cue_file)
            require(not output.exists(), "最终输出已存在，拒绝覆盖。")
            target.replace(output)
        result = {
            "status": "complete",
            "kind": "finish",
            "version": VERSION,
            "project": plan["project"],
            "revision": plan["revision"],
            "output": str(output),
            "sha256": file_digest(output),
            "subtitles": str(srt) if cue_file else None,
            "subtitle_count": len(plan["subtitles"]),
            "created": now(),
            "recipe": recipe,
            "media": verified,
            "reused": False,
            "contacted": False,
        }
        write(record, result)
        write(under(root, "latest.json"), result)
        write(under(root, f"states/{plan['revision']}.json"), result)
        return result
