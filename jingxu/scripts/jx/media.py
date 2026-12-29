"""Plain FFmpeg media boundaries. No shells, URLs or media-specific Python wheels."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from . import FPS, RATE
from .files import Error, atomic_bytes, require

SAMPLES = RATE // FPS
PROTOCOLS = "file,pipe"


def binaries():
    found = {name: shutil.which(name) for name in ("ffmpeg", "ffprobe")}
    require(all(found.values()), "请先准备 FFmpeg 和 ffprobe，并把它们放到命令路径。", "no_media_tools")
    return found


def call(cmd, *, timeout=1800, cwd=None, log=False):
    try:
        result = subprocess.run(
            [os.fspath(a) for a in cmd],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise Error(f"找不到媒体工具 {cmd[0]}。", "no_media_tools") from exc
    except subprocess.TimeoutExpired as exc:
        raise Error("媒体处理超时，已保留之前的片段。", "media_timeout") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace")[-1000:].strip()
        raise Error(f"媒体处理失败 {detail}", "media_error")
    return result.stderr if log else result.stdout


def ffmpeg(*args, **opts):
    return call(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-xerror",
            "-y",
            "-filter_threads",
            "2",
            "-filter_complex_threads",
            "2",
            *args,
        ],
        **opts,
    )


def probe(path, count=True):
    require(
        Path(path).is_file() and Path(path).stat().st_size > 0,
        f"影片丢失或为空 {path}。",
        "invalid_media",
    )
    command = [
        "ffprobe",
        "-v",
        "error",
        "-protocol_whitelist",
        PROTOCOLS,
        "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames,"
        "nb_read_frames,sample_rate,channels,duration,start_time:format=duration",
        "-of",
        "json",
    ]
    if count:
        command.append("-count_frames")
    result = json.loads(call(command + [Path(path).resolve()]))
    streams = result.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    require(v, f"缺少画面轨道 {Path(path).name}。", "invalid_media")

    def seconds(stream):
        try:
            value = float((stream or {}).get("duration", result.get("format", {}).get("duration", 0)))
        except (ValueError, TypeError):
            return 0
        return value if math.isfinite(value) and value > 0 else 0

    raw_fps = v.get("avg_frame_rate", "0/1")
    try:
        fps = float(Fraction(raw_fps))
    except (ValueError, ZeroDivisionError):
        fps = 0
    frames = v.get("nb_read_frames", v.get("nb_frames", ""))
    return {
        "width": v.get("width"),
        "height": v.get("height"),
        "fps": fps,
        "frames": int(frames) if str(frames).isdigit() else None,
        "seconds": seconds(v),
        "video": v["codec_name"],
        "audio": a["codec_name"] if a else None,
        "audio_seconds": seconds(a) if a else 0,
        "sample_rate": int(a.get("sample_rate", 0)) if a else 0,
        "channels": int(a.get("channels", 0)) if a else 0,
    }


def verify(path, frames, size=None, *, decode=False):
    info = probe(path, count=True)
    require(
        info["frames"] == frames and abs(info["fps"] - FPS) < 0.01,
        f"实际 {info['frames']} 帧、{info['fps']:.3f} fps，应为 {frames} 帧、24 fps。",
        "bad_timing",
    )
    for key in ("seconds", "audio_seconds"):
        require(
            abs(info[key] - frames / FPS) <= 1 / FPS + 0.00005, f"{key} 长度不符合剪辑单。", "bad_timing"
        )
    require(info["sample_rate"] == RATE and info["channels"] == 2, "需要 48 kHz 立体声。", "bad_audio")
    require(info["video"] == "h264", "视频编码异常。", "bad_codec")
    if size:
        require([info["width"], info["height"]] == list(size), "交付画幅不正确。", "bad_dimensions")
    if decode:
        ffmpeg(
            "-protocol_whitelist",
            PROTOCOLS,
            "-i",
            Path(path).resolve(),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        )
    return info


def normalize(
    source, dest, frames, size, start=0, *, allow_silent=False, required_raw=None, keep_end=False
):
    """Each self-contained intermediate has exact picture duration and lossless audio.

    ALAC avoids encoder priming and compresses silence. Encode AAC once for the entire edit.
    """
    src = probe(source, count=bool(required_raw))
    require(allow_silent or src["audio"], "生成结果没有音频轨道，拒绝假装成功。", "bad_audio")
    if required_raw:
        require(
            src["frames"] is not None and src["frames"] >= required_raw and abs(src["fps"] - FPS) < 0.01,
            "生成帧数或帧率不满足制作单。",
            "short_video",
        )
    else:
        require(
            src["seconds"] >= (start + frames - 0.5) / FPS,
            f"素材 {Path(source).name} 不足 {(start + frames) / FPS:g} 秒。",
            "short_video",
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    width, height = size
    seek = []
    if not required_raw and start >= FPS:
        # Seek near the clip before decoding. Keep up to one second for exact grid alignment.
        seconds = max(0, start // FPS - 1)
        if seconds:
            seek = ["-ss", str(seconds)]
            start -= seconds * FPS
    # Fit keyframe pairs across the requested edit interval, keeping their actual endpoints.
    stop = required_raw if keep_end and required_raw else start + frames
    extra = stop - (start + frames)
    vf = f"fps={FPS},trim=start_frame={start}:end_frame={stop},setpts=PTS-STARTPTS"
    af = f"aresample={RATE},atrim=start_sample={start * SAMPLES}:end_sample={stop * SAMPLES},asetpts=PTS-STARTPTS"
    if extra > 0:
        require(frames > 1, "保留首尾目标需要至少两帧。", "bad_timing")
        # Explicitly choose both endpoints. Rounding timestamps through an FPS
        # conversion can omit the very last image in a highly compressed short shot.
        vf += f",select='eq(n,round(selected_n*{stop - start - 1}/{frames - 1}))',setpts=N/({FPS}*TB)"
        speed = (stop - start) / frames
        while speed > 2:
            af += ",atempo=2"
            speed /= 2
        af += f",atempo={speed:.9f}"
    vf += (
        f",scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p"
    )
    af += (
        f",aformat=sample_rates={RATE}:channel_layouts=stereo,apad=whole_len={frames * SAMPLES},"
        f"atrim=end_sample={frames * SAMPLES},asetpts=N/SR/TB"
    )
    cmd = ["-protocol_whitelist", PROTOCOLS, *seek, "-i", Path(source).resolve()]
    if not src["audio"]:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate={RATE}"]
    ffmpeg(
        *cmd,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0" if src["audio"] else "1:a:0",
        "-map_metadata",
        "-1",
        "-vf",
        vf,
        "-af",
        af,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "3",
        "-crf",
        "17",
        "-bf",
        "0",
        "-g",
        "48",
        "-video_track_timescale",
        "24000",
        "-c:a",
        "alac",
        "-sample_fmt",
        "s16p",
        dest,
    )
    return verify(dest, frames, size)


def tail_frame(source, frames, dest):
    ffmpeg(
        "-protocol_whitelist",
        PROTOCOLS,
        "-i",
        Path(source).resolve(),
        "-vf",
        f"select=eq(n\\,{int(frames) - 1})",
        "-frames:v",
        "1",
        "-update",
        "1",
        dest,
    )
    require(dest.exists() and dest.stat().st_size, "无法读取接续末帧。", "missing_tail")


def assemble(files, lengths, out, size, codecs=None):
    """The concat list contains only generated ASCII filenames under a private directory."""
    require(len(files) == len(lengths) > 0, "合成任务没有完整的片段。")
    codecs = codecs or [probe(source, count=False)["audio"] for source in files]
    require(len(codecs) == len(files) and set(codecs) <= {"pcm_s16le", "alac"}, "不支持的中间音频编码。")
    out.parent.mkdir(parents=True, exist_ok=True)
    edit_list = out.parent / "timeline.ffconcat"
    lines = ["ffconcat version 1.0"]
    staged = {}
    mixed = len(set(codecs)) > 1
    for i, (source, frames) in enumerate(zip(files, lengths, strict=True)):
        temp = out.parent / f"take{i:04d}.mov"
        identity = (Path(source).resolve(), codecs[i])
        if identity in staged:
            temp = staged[identity]
        elif mixed and codecs[i] != "alac":
            # V1.0 used PCM. Adapt only the audio of those old files in local scratch.
            ffmpeg(
                "-protocol_whitelist",
                PROTOCOLS,
                "-i",
                Path(source).resolve(),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-c:v",
                "copy",
                "-video_track_timescale",
                "24000",
                "-c:a",
                "alac",
                "-sample_fmt",
                "s16p",
                temp,
            )
        else:
            try:
                os.link(source, temp)
            except OSError:
                shutil.copyfile(source, temp)
        staged[identity] = temp
        lines += [f"file {temp.name}", f"duration {frames / FPS:.9f}"]
    atomic_bytes(edit_list, ("\n".join(lines) + "\n").encode("ascii"))
    # On Windows '#' in the absolute path would be interpreted as a URL fragment by concat.
    ffmpeg(
        "-protocol_whitelist",
        PROTOCOLS,
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        edit_list.name,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-c:v",
        "copy",
        "-video_track_timescale",
        "24000",
        "-af",
        "asetpts=N/SR/TB",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        out.name,
        cwd=out.parent,
    )
    return verify(out, sum(lengths), size, decode=True)


def timestamp(frame):
    ms = (frame * 1000 + FPS // 2) // FPS
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def subtitles(items):
    return "".join(
        f"{i}\n{timestamp(sc['start'])} --> {timestamp(sc['end'])}\n{sc['text']}\n\n"
        for i, sc in enumerate(items, 1)
    ).encode("utf-8")
