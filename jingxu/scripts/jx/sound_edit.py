"""Optional local sound finishing. Preserve the picture clock and accepted local recordings."""

from __future__ import annotations

import math
import struct
import wave

from . import FPS, RATE, media
from .files import integer, require

CONTROL_RATE = 2400  # 100 control samples per video frame, upsampled by libswresample.


def hard_cuts(plan):
    cuts = []
    for prev, shot in zip(plan["shots"][:-1], plan["shots"][1:], strict=True):
        if shot["join"] != "cut":
            continue
        if (
            shot.get("source_sha256")
            and prev.get("source_sha256") == shot["source_sha256"]
            and shot.get("source_frame") == prev.get("source_frame", 0) + prev["frames"]
        ):
            continue
        cuts.append(shot["start"])
    return cuts


def write_envelope(path, frames, marks, ms):
    """A small control signal for smooth in/out curves. Never duplicate or shorten program audio."""
    integer(ms, 1, 50, "切口柔化毫秒")
    width = round(CONTROL_RATE * ms / 1000)
    ticks = CONTROL_RATE // FPS
    total = frames * ticks
    samples = [
        round(32767 * math.sin(math.pi * abs(i) / (2 * width)) ** 2) for i in range(-width, width + 1)
    ]
    ramp = struct.pack("<" + "h" * len(samples), *samples)
    slab = b"\xff\x7f" * 8192
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(CONTROL_RATE)
        out.setnframes(total)

        def unity(count):
            require(count >= 0, "声音柔化范围相互重叠。", "bad_timing")
            while count:
                n = min(count, 8192)
                out.writeframesraw(slab[: n * 2])
                count -= n

        cursor = 0
        for mark in marks:
            center = mark * ticks
            unity(center - width - cursor)
            out.writeframesraw(ramp)
            cursor = center + width + 1
        unity(total - cursor)


def mix_graph(
    mode, offset, frames, voice_db, bed_db, *, voice=True, ambience=None, ambience_db=-14, envelope=None
):
    """Only explicitly selected tracks enter this graph. All output paths are sample-limited."""
    samples = frames * media.SAMPLES
    whole = f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB"
    convert = f"aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=N/SR/TB"
    narration = f"[1:a:0]{convert},volume={voice_db:g}dB,adelay={offset * media.SAMPLES}S:all=1,{whole}"
    limit = f"alimiter=limit=0.94:latency=1:level=0,{whole}[mixed]"
    if voice and mode == "replace":
        require(ambience is None and envelope is None, "替换原声模式不能同时指定环境声和原声处理。")
        return narration + "," + limit
    gain = bed_db if voice else 0
    parts = [f"[0:a:0]{convert},volume={gain:g}dB,{whole}[original]"]
    bed = "original"
    if envelope is not None:
        parts.extend(
            [
                f"[{envelope}:a:0]aresample={RATE},pan=stereo|c0=c0|c1=c0,"
                f"aformat=sample_fmts=fltp,{whole}[envelope]",
                f"[{bed}][envelope]amultiply[soft]",
            ]
        )
        bed = "soft"
    if ambience is not None:
        parts.extend(
            [
                f"[{ambience}:a:0]{convert},volume={ambience_db:g}dB,{whole}[ambience]",
                f"[{bed}][ambience]amix=inputs=2:duration=first:normalize=0[base]",
            ]
        )
        bed = "base"
    if not voice:
        parts.append(f"[{bed}]" + limit)
    else:
        require(mode in ("mix", "duck"), "声音模式需为 replace、mix 或 duck。")
        if mode == "duck":
            parts.extend(
                [
                    narration + ",asplit=2[vo][key]",
                    f"[{bed}][key]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[duck]",
                ]
            )
            bed = "duck"
        else:
            parts.append(narration + "[vo]")
        parts.append(f"[{bed}][vo]amix=inputs=2:duration=first:normalize=0,{limit}")
    return ";".join(parts)
