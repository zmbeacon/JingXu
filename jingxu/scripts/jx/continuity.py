"""Version 3 additions. Durations are integer frames, never accumulated floating point."""

from __future__ import annotations

import math
import re
import json
from pathlib import Path

from . import FPS, media
from .files import asset, file_digest, known, number, require, string

VIDEO = {".mp4", ".mov", ".mkv", ".webm"}
SOUND = {".wav", ".flac", ".m4a", ".mp3"}


def anchor_lengths(total, nominal, *, from_motion, inside_motion, overlap, chain):
    """Reserve the repeated head inside the 362-frame grid and distribute the rest.

    Preserve the desired count when possible, and add just one extra segment if the
    per-clip motion context leaves too little space. The first clip may have room
    for more frames than later ones, especially with a 39-frame guide.
    """
    if not (from_motion or inside_motion):
        return nominal

    def guided(i):
        if i == 0:
            return from_motion
        return bool(inside_motion and not (chain and i % chain == 0))

    n = len(nominal)
    while True:
        capacities = [min(15 * FPS, 362 - (overlap if guided(i) else 0)) for i in range(n)]
        if sum(capacities) >= total:
            break
        n += 1
    lengths = [min(cap, ((i + 1) * total) // n - (i * total) // n) for i, cap in enumerate(capacities)]
    deficit = total - sum(lengths)
    while deficit:
        available = [i for i, cap in enumerate(capacities) if cap > lengths[i]]
        require(available, "无法在模型允许的帧数内分配重叠。")
        step = max(1, deficit // len(available))
        for i in available:
            take = min(step, capacities[i] - lengths[i], deficit)
            deficit -= take
            lengths[i] += take
    return lengths


def timed_text(items, length, cursor, label):
    require(isinstance(items, list) and len(items) <= 3600, f"{label} 的 cues 需为有序字幕列表。")
    prev = 0
    result = []
    for i, cue in enumerate(items):
        known(cue, {"start", "end", "text"}, f"{label} 第 {i + 1} 句")

        def time_value(k, entry=cue):
            n = number(entry.get(k), 0, length / FPS, f"{label}.cues.{k}")
            req = n * FPS
            nearest = round(req)
            require(abs(req - nearest) < 0.0001, "字幕时间须落在 24 fps 的整数帧上。")
            return nearest

        start, end = time_value("start"), time_value("end")
        require(prev <= start < end <= length, f"{label} 第 {i + 1} 句字幕重叠、倒序或超界。")
        text = " ".join(string(cue.get("text"), "字幕", 400).splitlines())
        result.append({"start": cursor + start, "end": cursor + end, "text": text})
        prev = end
    return result


def inspect_reference(path, kind):
    """Read bounded local media without permitting manifests or network protocols."""
    path = Path(path)
    require(
        path.suffix.lower() in (VIDEO if kind == "video" else SOUND),
        f"不支持的参考素材类型 {path.name}。",
    )
    spec = json.loads(
        media.call(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-format_whitelist",
                "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,flac,mp3",
                "-show_entries",
                "stream=codec_type,width,height,duration:format=duration",
                "-of",
                "json",
                path,
            ],
            timeout=25,
        )
    )
    tracks = [x for x in spec.get("streams", []) if x.get("codec_type") == kind]
    require(tracks, f"参考文件缺少需要的 {kind} 轨道。")
    times = []
    for v in (tracks[0].get("duration"), spec.get("format", {}).get("duration")):
        try:
            n = float(v)
        except (ValueError, TypeError):
            continue
        if math.isfinite(n) and n > 0:
            times.append(n)
    require(
        times and min(times) >= 1.999 and max(times) <= 15.001,
        "每条参考视频或声音时长须在 2 至 15 秒内。",
    )
    if kind == "video":
        pix = tracks[0]["width"] * tracks[0]["height"]
        require(0 < pix <= 4096 * 2160, "参考视频尺寸过大，先缩小至 4K 以内。")
    return times[0]


def reference_groups(scene, root, catalog, image_count):
    videos = scene.get("videos", [])
    audios = scene.get("audios", [])
    require(
        isinstance(videos, list) and isinstance(audios, list) and len(videos) <= 3 and len(audios) <= 3,
        "视频和声音参考各最多 3 个。",
    )
    require(image_count + len(videos) + len(audios) <= 12, "参考素材总数不得超过 12。")
    require(not audios or image_count or videos, "声音参考须搭配至少一张图片或一个视频。")
    for kind, files in (("video", videos), ("audio", audios)):
        total = 0.0
        for ref in files:
            require(isinstance(ref, str) and ref == ref.strip(), "参考素材路径需为非空相对路径。")
            file = asset(root, ref, "参考素材")
            require(file.stat().st_size <= 20 * 1024**2, "单个参考素材需控制在 20 MiB 内。")
            total += inspect_reference(file, kind)
            if ref not in catalog:
                catalog[ref] = {"bytes": file.stat().st_size, "sha256": file_digest(file), "kind": kind}
            require(catalog[ref].get("kind") == kind, "同一文件不能被当作不同种类的素材。")
        require(total <= 15.001, "同类视频或音频参考的总长不能超过 15 秒。")
    return videos, audios


def tags_match(prompt, groups, label):
    for name, num in re.findall(r"<(Picture|Video|Audio)\s+([0-9]+)>", prompt):
        require(len(num) <= 2 and 1 <= int(num) <= len(groups[name]), f"{label} 的 {name} 参考编号越界。")


def insert_frames(shot):
    return shot.get("guide_frames", 1 if shot["parent"] else 0)


def tail_pair(source, count, overlap, canvas, folder, include_audio=True):
    """Use the end of the accepted *edit*, not unneeded frames of a raw sample."""
    import wave

    require(overlap in (5, 22, 39) and count >= overlap, "前一段不足以提取运动参考。")
    start = count - overlap
    width, height = canvas
    frames = folder / "bridge.mp4"
    vf = (
        f"trim=start_frame={start}:end_frame={count},setpts=PTS-STARTPTS,"
        f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={width}:{height},setsar=1,format=yuv420p"
    )
    media.ffmpeg(
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-i",
        Path(source).resolve(),
        "-map",
        "0:v:0",
        "-an",
        "-map_metadata",
        "-1",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-crf",
        "13",
        "-preset",
        "veryfast",
        frames,
    )
    info = media.probe(frames)
    require(
        info["frames"] == overlap and info["fps"] == FPS,
        "末段参考帧数不完整，未提交生成。",
        "guide_mismatch",
    )
    audio = None
    if include_audio:
        audio = folder / "bridge.wav"
        af = f"aresample={media.RATE},atrim=start_sample={start * media.SAMPLES}:end_sample={count * media.SAMPLES},asetpts=PTS-STARTPTS"
        media.ffmpeg(
            "-protocol_whitelist",
            media.PROTOCOLS,
            "-i",
            Path(source).resolve(),
            "-map",
            "0:a:0",
            "-vn",
            "-map_metadata",
            "-1",
            "-af",
            af,
            "-ar",
            str(media.RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            audio,
        )
        with wave.open(str(audio), "rb") as waveform:
            require(
                waveform.getnframes() == overlap * media.SAMPLES, "末段声音采样数不足。", "guide_mismatch"
            )
    return frames, audio


def convert_ref(source, folder, kind, index):
    """Bound the memory of uploaded references and keep voice and picture tags separate."""
    src = Path(source).resolve()
    args = [
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-format_whitelist",
        "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,flac,mp3",
        "-i",
        src,
        "-map_metadata",
        "-1",
        "-t",
        "15",
    ]
    if kind == "video":
        path = folder / f"ref{index}.mp4"
        media.ffmpeg(
            *args,
            "-map",
            "0:v:0",
            "-vf",
            "fps=24,scale=w='min(1024,iw)':h='min(1024,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-an",
            path,
        )
        facts = media.probe(path)
        require(48 <= facts["frames"] <= 360, "规范化后视频参考实际长度不足或超限。")
        return path
    path = folder / f"ref{index}.wav"
    media.ffmpeg(*args, "-map", "0:a:0", "-c:a", "pcm_s16le", "-ac", "2", "-ar", "32000", "-vn", path)
    return path


def validate_for_upload(path, kind):
    """Decode the declared local asset before a billed machine is requested."""
    path = Path(path).resolve()
    require(kind in ("image", "video", "audio"), "未知参考素材种类。")
    formats = (
        "png_pipe,jpeg_pipe,webp_pipe,image2"
        if kind == "image"
        else "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,flac,mp3"
    )
    options = ["-protocol_whitelist", media.PROTOCOLS, "-format_whitelist", formats]
    if kind == "image":
        # The same compressed size can hide vastly different decoded allocations.
        raw = media.call(
            [
                "ffprobe",
                "-v",
                "error",
                *options,
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,codec_name",
                "-of",
                "json",
                path,
            ],
            timeout=25,
        )
        streams = json.loads(raw).get("streams", [])
        require(
            len(streams) == 1 and streams[0].get("codec_name") in ("png", "mjpeg", "webp"),
            "请使用单帧 PNG、JPEG 或 WebP 参考图。",
            "bad_reference",
        )
        pixels = streams[0].get("width", 0) * streams[0].get("height", 0)
        require(
            0 < pixels <= 24_000_000, "请先将参考图缩到 2400 万像素以内，减少解码内存。", "bad_reference"
        )
    command = [*options, "-threads", "2", "-i", path, "-map", "0:a:0" if kind == "audio" else "0:v:0"]
    if kind == "image":
        command += ["-frames:v", "1"]
    else:
        command += ["-t", "15.05"]
    media.ffmpeg(*command, "-f", "null", "-", timeout=100)
