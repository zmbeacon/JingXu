"""A small, unmistakably offline timing slate. All artwork is generated locally."""

from __future__ import annotations

from . import FPS, RATE
from .media import ffmpeg

# Original five-column display glyphs. The test pattern never loads fonts or media.
_GLYPHS = {
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 14),
    "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 25, 21, 19, 19, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "X": (17, 17, 10, 4, 10, 17, 17),
    ".": (0, 0, 0, 0, 0, 0, 4),
    "/": (1, 1, 2, 4, 8, 16, 16),
    " ": (0,) * 7,
}
PALETTE = ("54E4CD", "FFBC6B", "85BAFF", "ED97B5", "BEDE6D")


def slate(path, size, number, raw_frames, target_frames):
    w, h = size
    accent = PALETTE[(number - 1) % len(PALETTE)]
    bg = bytearray(bytes.fromhex("0C1D2A") * (w * h))
    pad = min(w, h) // 13

    def box(x, y, dx, dy, rgb):
        start, end = max(0, x), min(w, x + dx)
        if start >= end:
            return
        row = bytes.fromhex(rgb) * (end - start)
        for yi in range(max(0, y), min(h, y + dy)):
            bg[(yi * w + start) * 3 : (yi * w + end) * 3] = row

    def word(x, y, scale, value, col):
        for c in value:
            for r, code in enumerate(_GLYPHS[c]):
                for j in range(5):
                    if code & (16 >> j):
                        box(x + j * scale, y + r * scale, scale, scale, col)
            x += 6 * scale

    unit = max(2, min(w, h) // 185)
    white = "F0F6F6"
    word(pad, pad, unit, "JINGXU", white)
    word(w - pad - 11 * 6 * unit, pad, unit, "OFFLINE / 1", accent)
    box(pad, pad * 2, w - pad * 2, 1, "426272")
    label = f"{number:02d}"
    size1 = min((w - 2 * pad) // (len(label) * 6), (h - 6 * pad) // 10)
    ty = (h - size1 * 7) // 2
    word(pad, ty, size1, label, white)
    left = pad + len(label) * 6 * size1 + pad
    if w - left > 8 * unit * 6 + pad:
        word(left, ty, unit, "SHOT", accent)
        word(left, ty + unit * 13, unit, f"{target_frames:03d} FR", white)
        for z in range(12):
            box(
                left + z * unit * 4,
                ty + 7 * size1 - (2 + z % 5) * unit,
                unit * 2,
                (2 + z % 5) * unit,
                accent if z <= number % 12 else "365266",
            )
    box(pad, h - pad * 2, w - 2 * pad, 1, "426272")
    word(pad, h - pad - 7 * unit, unit, "24 FPS", white)
    word(w - pad - 10 * unit * 6, h - pad - 7 * unit, unit, "TEST SLATE", accent)
    import tempfile
    from pathlib import Path

    with tempfile.NamedTemporaryFile(suffix=".ppm", dir=path.parent, delete=False) as scratch:
        image = Path(scratch.name)
    try:
        image.write_bytes(f"P6\n{w} {h}\n255\n".encode("ascii") + bg)
        # Overlay moves in frame time. Silence is deliberate and flagged by the demo provider.
        filt = (
            f"[0:v][1:v]overlay=x='-W+min(1,(n+1)/{raw_frames})*W':y=H-h:"
            "eval=frame:format=auto,format=yuv420p[v]"
        )
        ffmpeg(
            "-framerate",
            str(FPS),
            "-loop",
            "1",
            "-i",
            image,
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x{accent}:s={w}x8:r={FPS}",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=sample_rate={RATE}:channel_layout=stereo",
            "-filter_complex",
            filt,
            "-map",
            "[v]",
            "-map",
            "2:a",
            "-t",
            f"{raw_frames / FPS:.9f}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-metadata",
            "title=JingXu OFFLINE TEST SLATE",
            path,
        )
    finally:
        image.unlink(missing_ok=True)
