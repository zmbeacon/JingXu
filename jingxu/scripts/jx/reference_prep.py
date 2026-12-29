"""Prepare only the selected reference track on the local machine before packing a future job."""

from __future__ import annotations

import tempfile
import wave
from pathlib import Path

from . import FPS, media
from .continuity import SOUND, VIDEO, inspect_reference, validate_for_upload
from .files import number, require
from .plan import frame_number, source_in_frame
from .production import publish


def prepare(source, folder, kind, *, start, seconds):
    """Never carry incidental audio, chapters, data streams or subtitles into a visual guide."""
    require(kind in ("video", "audio"), "请明确选择 video 画面或 audio 声音。")
    source = Path(source).resolve()
    folder = Path(folder).absolute()
    require(
        source.is_file() and source.suffix.lower() in (VIDEO if kind == "video" else VIDEO | SOUND),
        "请选择可用的本地音视频文件。",
        "missing_asset",
    )
    require(not folder.is_symlink(), "参考素材目录不能是链接。", "unsafe_path")
    folder = folder.resolve()
    offset = source_in_frame(start)
    length = frame_number(number(seconds, 2, 15, "参考时长"), "参考长度")
    duration = length / FPS
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="local-reference-") as scratch:
        stage = Path(scratch)
        args = [
            "-protocol_whitelist",
            media.PROTOCOLS,
            "-format_whitelist",
            "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,flac,mp3",
            "-ss",
            f"{offset / FPS:.9f}",
            "-threads",
            "2",
            "-i",
            source,
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-sn",
            "-dn",
        ]
        if kind == "video":
            out = stage / "visual.mp4"
            media.ffmpeg(
                *args,
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                f"fps={FPS},trim=end_frame={length},setpts=PTS-STARTPTS,"
                "scale=w='min(1024,iw)':h='min(1024,ih)':force_original_aspect_ratio=decrease:"
                "force_divisible_by=2,setsar=1,format=yuv420p",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-crf",
                "17",
                "-maxrate",
                "6400k",
                "-bufsize",
                "6600k",
                "-movflags",
                "+faststart",
                out,
            )
            facts = media.probe(out)
            require(
                facts["frames"] == length and facts["fps"] == FPS and facts["audio"] is None,
                "画面取片不足或输出仍有声音，未提交。",
                "short_video",
            )
        else:
            out = stage / "sound.wav"
            samples = round(duration * 32000)
            media.ffmpeg(
                *args,
                "-map",
                "0:a:0",
                "-vn",
                "-af",
                f"aresample=32000,atrim=end_sample={samples},asetpts=N/SR/TB",
                "-c:a",
                "pcm_s16le",
                "-ar",
                "32000",
                "-ac",
                "2",
                out,
            )
            with wave.open(str(out), "rb") as wav:
                require(wav.getnframes() == samples, "原声长度不足，未补静音。", "short_audio")
        require(out.stat().st_size <= 20 * 1024**2, "参考副本大于 20 MiB，请缩短片段。", "bundle_size")
        inspect_reference(out, kind)
        validate_for_upload(out, kind)
        info = publish(out, folder, "ref-" + kind)
    return {
        "status": "complete",
        "kind": kind,
        "output": str(folder / info["name"]),
        "seconds": duration,
        "start": offset / FPS,
        "video_track": kind == "video",
        "audio_track": kind == "audio",
        "field": "videos" if kind == "video" else "audios",
        "sha256": info["sha256"],
        "bytes": info["bytes"],
        "contacted": False,
        "note": "已在本机仅保留所选轨道。使用时填入相对于制作单的路径。请先核对副本内容和使用授权。",
    }
