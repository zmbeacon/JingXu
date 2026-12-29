"""Original procedural field-test film. All positions are in a 1600 by 900 drawing plane.

There are no downloaded pictures, characters or recordings. Motion is authored in
seconds, independent of encoding. The rendering extras are not used by the Skill.
"""

from __future__ import annotations

import math
import os
import random
from functools import lru_cache
from math import cos, sin, pi
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops

WIDTH, HEIGHT = 1600, 900
DURATIONS = (10, 14, 12, 11, 13)
IDS = ("shore", "sail", "beam", "turn", "home")
STARTS = tuple(sum(DURATIONS[:i]) for i in range(5))
NIGHT = (0.03, 0.15, 0.42, 0.72, 0.86, 1.0)
HORIZONS = (443, 376, 511, 273, 424)
SCALE = 1.5
PW, PH = round(WIDTH * SCALE), round(HEIGHT * SCALE)
OUT = (1344, 756)


def clamp(value, a=0.0, b=1.0):
    return max(a, min(b, value))


def fade(value):
    x = clamp(value)
    return x * x * (3 - 2 * x)


@lru_cache(maxsize=512)
def rgb(col):
    if isinstance(col, str):
        return tuple(bytes.fromhex(col.lstrip("#")))
    return tuple(col[:3])


def alpha(col, a):
    return (*rgb(col), round(clamp(a, 0, 255)))


def mix(a, b, t):
    a, b = rgb(a), rgb(b)
    return tuple(round(a[i] + (b[i] - a[i]) * clamp(t)) for i in range(3))


def px(v):
    return round(SCALE * v)


def gradient(w, h, steps):
    colors = np.array([rgb(c) for _, c in steps])
    rows = np.linspace(0, 1, h)
    grid = np.column_stack([np.interp(rows, [s[0] for s in steps], colors[:, i]) for i in range(3)])
    return Image.fromarray(np.rint(grid).astype(np.uint8)[:, None, :]).resize(
        (w, h), Image.Resampling.NEAREST
    )


@lru_cache(maxsize=24)
def halo_mask(a):
    v = np.linspace(-1, 1, 241, dtype=np.float32)
    f = np.maximum(0.0, 1.0 - np.sqrt(v[:, None] ** 2 + v[None, :] ** 2))
    return Image.fromarray(np.rint((f**2) * a).astype(np.uint8))


@lru_cache(maxsize=20)
def font(size, kind):
    base = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    files = {"main": "msyh.ttc", "strong": "msyhbd.ttc", "title": "simkai.ttf", "mono": "consolab.ttf"}
    name = base / files[kind]
    if not name.exists():
        name = Path(
            os.environ.get("JINGXU_SAMPLE_FONT", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
        )
    if not name.is_file():
        raise RuntimeError("开发样片需要中文字体，请通过 JINGXU_SAMPLE_FONT 指定字体文件。")
    return ImageFont.truetype(str(name), size)


class Canvas:
    def __init__(self):
        self.img = Image.new("RGB", (PW, PH), (16, 30, 50))
        self.draw = ImageDraw.Draw(self.img, "RGBA")

    def polygon(self, coords, col):
        self.draw.polygon(
            [(px(x), px(y)) for x, y in coords], fill=rgb(col) if isinstance(col, str) else col
        )

    def line(self, coords, col, w=1):
        self.draw.line(
            [(px(x), px(y)) for x, y in coords],
            fill=rgb(col) if isinstance(col, str) else col,
            width=max(1, px(w)),
            joint="curve",
        )

    def rect(self, x, y, w, h, col):
        self.draw.rectangle(
            (px(x), px(y), px(x + w), px(y + h)), fill=rgb(col) if isinstance(col, str) else col
        )

    def oval(self, x, y, w, h, col):
        self.draw.ellipse(
            (px(x - w), px(y - h), px(x + w), px(y + h)), fill=rgb(col) if isinstance(col, str) else col
        )

    def glow(self, x, y, w, h, col, strength):
        if w <= 0 or h <= 0 or strength < 0.7:
            return
        box = (px(x - w), px(y - h), px(x + w), px(y + h))
        dim = (box[2] - box[0], box[3] - box[1])
        if min(dim) > 0:
            mask = halo_mask(round(clamp(strength, 1, 255))).resize(dim, Image.Resampling.BILINEAR)
            self.img.paste(rgb(col), box, mask)

    def text(self, txt, x, y, size, color, *, kind="main", anchor="mm", stroke=0):
        self.draw.text(
            (px(x), px(y)),
            txt,
            font=font(px(size), kind),
            anchor=anchor,
            fill=rgb(color) if isinstance(color, str) else color,
            stroke_width=px(stroke),
            stroke_fill=alpha("081825", 125),
        )

    def place(self, x, y, s=1.0, angle=0.0):
        return Local(self, x, y, s, angle)


class Local:
    """A rigid basis for a hull, a lantern or a shoreline detail."""

    def __init__(self, target, x, y, scale, angle):
        self.c = target
        self.x, self.y, self.s = x, y, scale
        self.a, self.b = scale * cos(angle), scale * sin(angle)

    def xy(self, x, y):
        return (self.x + x * self.a - y * self.b, self.y + x * self.b + y * self.a)

    def poly(self, p, c):
        self.c.polygon([self.xy(x, y) for x, y in p], c)

    def line(self, p, c, w=1):
        self.c.line([self.xy(x, y) for x, y in p], c, self.s * w)

    def box(self, x, y, w, h, c):
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], c)

    def circle(self, x, y, r, c):
        self.c.oval(*self.xy(x, y), r * self.s, r * self.s, c)

    def glow(self, x, y, w, h, c, a):
        self.c.glow(*self.xy(x, y), w * self.s, h * self.s, c, a)


def rngs(seed, count, columns):
    r = random.Random(seed)
    return tuple(tuple(r.random() for j in range(columns)) for i in range(count))


STARS = rngs(923, 239, 5)
CLOUDS = rngs(773, 19, 7)
WAVES = rngs(419, 1710, 7)
SPARKLE = rngs(145, 247, 5)


def sky(c, scene, t, f, n, horizon):
    high = mix("384e77", "071329", n)
    low = mix("f47e62", "216582", n)
    edge = mix("ffcf86", "55979b", n)
    c.img.paste(
        gradient(
            PW, px(horizon) + 3, [(0, high), (0.42, mix("936b85", "102f54", n)), (0.79, low), (1, edge)]
        )
    )
    # A setting sun and a waxing sliver, each with its own atmospheric falloff.
    sx = (535, 338, 200, 1260, 1095)[scene] - f * (68, 270, 110, 48, 33)[scene]
    sy = (horizon - 108 + 126 * f, horizon - 19 + 102 * f, horizon + 103, horizon + 160, horizon + 150)[
        scene
    ]
    if n < 0.71:
        c.glow(sx, sy, 860, 501, "ff8751", 185 * (1 - n))
        c.glow(sx, sy, 535, 360, "ffc372", 198 * (1 - n))
        c.glow(sx, sy, 188, 156, "ffed9a", 182 * (1 - n))
        rad = 65 if scene == 0 else 73
        c.oval(sx, sy, rad, rad, mix("fffad4", "ffb272", n))
    if n > 0.19:
        for x, y, d, a, b in STARS:
            yy = y * horizon * 0.89
            k = fade((n - 0.18) / 0.53) * (1 - 0.68 * y * y)
            strength = (119 + 92 * (0.5 + 0.5 * cos(a * 12 + t * (1.4 + b * 0.5)))) * k
            if strength > 6:
                xx = x * WIDTH - 13 * f - 4 * sin(t * 0.08)
                r = 0.39 + d * d * 1.32
                c.oval(xx, yy, r, r, alpha("f8e9cc", strength))
                if d > 0.975:
                    c.line([(xx - 4, yy), (xx + 4, yy)], alpha("f8e9cc", strength * 0.6), 0.7)
                    c.line([(xx, yy - 4), (xx, yy + 4)], alpha("f8e9cc", strength * 0.6), 0.7)
    moon_x = (1440, 1230, 416, 1162, 989)[scene] - 24 * f
    moon_y = (60, 98, 175, 86, 119)[scene] + 10 * cos(t * 0.1)
    if n > 0.27:
        a = fade((n - 0.27) / 0.55)
        r = (25, 32, 46, 26, 44)[scene]
        c.glow(moon_x, moon_y, r * 4.2, r * 4, "d2eef5", a * 85)
        # Polygon follows the arc of two displaced disks, leaving the sky untouched.
        light = []
        tilt = -0.58
        for j in range(82):
            q = (j / 81) * pi
            x = -r * sin(q)
            y = -r * cos(q)
            light.append((moon_x + x * cos(tilt) - y * sin(tilt), moon_y + x * sin(tilt) + y * cos(tilt)))
        for j in range(82):
            q = (1 - j / 81) * pi
            x = -r * 0.50 * sin(q)
            y = -r * cos(q)
            light.append((moon_x + x * cos(tilt) - y * sin(tilt), moon_y + x * sin(tilt) + y * cos(tilt)))
        c.polygon(light, alpha("fff5d4", 244 * a))
    # Scattered, flat-edged clouds. Closer groups move faster.
    for i, (x, y, v, a, b, d, k) in enumerate(CLOUDS):
        pos = (x * 2550 + t * (5 + 8 * k) - f * (70 + scene * 18)) % 2550 - 480
        level = horizon * (0.12 + y * 0.79)
        width = 250 + 523 * v
        height = (4 + 22 * d) * (0.55 + v * 0.4)
        if scene >= 3:
            height *= 0.6
        tint = mix("76506c", "0b2950", n)
        bottom = mix("ffbf78", "36628b", n)
        opacity = 55 + 48 * a
        points = []
        for idx in range(34):
            u = idx / 33
            envelope = sin(pi * u) ** 0.8
            crest = (
                0.55
                + 0.22 * cos(u * 13 + b * 7)
                + 0.15 * sin(u * 31 + d * 24)
                + 0.06 * cos(u * 67 + a * 6)
            ) * height
            points.append((pos + width * u, level - envelope * crest + u * (v - 0.5) * 5))
        foot = [
            (pos + width * 0.67, level + height * 0.14),
            (pos + width * 0.41, level + height * 0.12),
            (pos + width * 0.14, level + height * 0.08),
        ]
        c.polygon(points + foot, alpha(tint, opacity))
        c.line([points[-1]] + foot + [points[0]], alpha(bottom, 89 * (1 - n) + 13), 1.2)
        c.line(
            [
                (pos + width * 0.22, level + 6 + height * 0.1),
                (pos + width * 0.62, level + 6 + height * 0.08),
            ],
            alpha(bottom, 88 * (1 - n) + 16),
            1.0,
        )
    for i in range(20):
        x = (i * 337 + t * 11.5) % 1760 - 160
        y = horizon - 5 - ((i * 181) % 105)
        length = 45 + (17 * i) % 252
        c.polygon(
            [(x, y), (x + length, y + 1.8), (x + length * 0.28, y + 2.7)],
            alpha(mix("ffd07d", "668ca5", n), 35 + (i % 3) * 16),
        )
    return sx, sy, moon_x


def coastline(c, scene, t, f, n, horizon):
    """Angular layers with different apparent rates of travel."""
    for layer in range(3):
        line = []
        parallax = (8 + 9 * layer) * f * (7.6 if scene == 1 else 1.5)
        gap = 48 - 6 * layer
        seed = scene * 600 + 100 * layer
        rng = random.Random(895 + seed)
        for i in range(-2, 60):
            wx = i * gap
            x = wx - parallax
            a = wx * 0.0062 + scene * 5.7 + layer * 11
            height = (
                0.60 + 0.25 * sin(a) + 0.14 * cos(a * 2.1) + 0.105 * sin(a * 3.13) + rng.random() * 0.19
            )
            height *= (150, 100, 53)[layer] if scene not in (3,) else (80, 54, 26)[layer]
            y = horizon + 4 - height + 14 * layer + 6 * math.cos(a * 1.4)
            line.append((x, y))
        # Preserve the sun's reflection with a channel between two headlands.
        adjusted = []
        center = (470, 230, 535, 864, 630)[scene]
        for x, y in line:
            strength = clamp((abs(x - center) - 49 - 93 * layer) / 375)
            height = max(0, horizon - y) * (0.09 + 0.91 * fade(strength))
            adjusted.append((x, horizon - height))
        line = adjusted
        colors = (("b17276", "35547a"), ("855e73", "204160"), ("474e66", "12314c"))
        color = mix(*colors[layer], n)
        c.polygon(line + [(line[-1][0], horizon + 10), (line[0][0], horizon + 10)], color)
        for i in range(1, len(line)):
            x0, y0 = line[i - 1]
            x1, y1 = line[i]
            if y1 > y0 + 3:
                c.polygon(
                    [(x0, y0), (x1, y1), (x1 + gap * 0.4, horizon + 3), (x0 + gap * 0.12, y0 + 14)],
                    alpha("0b1431", 22 + 9 * layer),
                )
            elif y0 - y1 > 8:
                c.polygon(
                    [(x0, y0), (x1, y1), (x1 - 9, y1 + 14), (x0 - 12, y0 + 6)],
                    alpha(mix("f6a46d", "679ab2", n), 42),
                )
        if layer == 1:
            c.glow(center, horizon, 700, 139, mix("ffc27c", "66b0bb", n), 79)
    c.rect(0, horizon - 1, WIDTH, 4, mix("ac7774", "457d91", n))


def shimmer(c, x, y, width, length, col, t, strength=1.0, count=150, seed=0):
    for i, (a, b, k, u, v) in enumerate(SPARKLE[:count]):
        z = a**1.26
        phase = t * (1.25 + u) + b * 33 + seed
        xx = x + width * (b - 0.5) * (0.65 + 0.55 * z) + sin(phase * 0.7) * width * 0.127
        yy = y + length * z + sin(phase) * 2.4
        r = (1.6 + width * (0.025 + 0.096 * k)) * (0.3 + 0.7 * (0.5 + 0.5 * sin(phase)))
        value = (0.1 + 0.9 * (0.5 + 0.5 * cos(phase * 0.88))) * clamp(1.0 - abs(b - 0.5) * 1.38)
        if yy < 901 and value * strength > 0.02:
            c.line(
                [(xx - r, yy), (xx + r, yy + 0.3 * sin(phase))],
                alpha(col, 225 * value * strength),
                0.9 + z * 1.6,
            )


def sea(c, scene, t, f, n, horizon, sx, sy, mx):
    horizon = round(horizon)
    deep = mix("10324c", "051a34", n)
    mid = mix("386585", "0e3a56", n)
    edge = mix("d59180", "427c87", n)
    start = px(horizon)
    c.img.paste(
        gradient(
            PW, PH - start, [(0.0, edge), (0.115, mix("9d7a84", "235675", n)), (0.38, mid), (1, deep)]
        ),
        (0, start),
    )
    c.line([(0, horizon), (WIDTH, horizon)], alpha("fff1bc", 130), 1)
    # Wave dashes move at different rates with distance. Stationary textures are avoided.
    drift = (16, 111, 18, 34, 5)[scene]
    near = mix("092843", "031628", n)
    pale = mix("ffce9d", "6aabc1", n)
    for i, (a, b, d, k, p, m, u) in enumerate(WAVES):
        z = b**1.62
        x = (a * 2050 + 35 * d - t * (drift + 19 * u) * (0.16 + z)) % 2050 - 220
        phase = t * (0.88 + 1.2 * k) + a * 62 + p * 16
        y = horizon + z * (HEIGHT - horizon + 37) + sin(phase) * z * 6.1
        if y > 911:
            continue
        arc = cos(phase * 0.71) * 1.95 * z
        width = (3 + 111 * (d * d)) * (0.21 + 1.6 * z) * (0.72 + 0.25 * sin(phase + 0.32))
        dark = m < 0.62
        color = near if dark else pale
        brightness = 0.55 + 0.43 * sin(phase + 0.5)
        opacity = (58 + 112 * p) * brightness * (0.65 if not dark else 1.0)
        c.polygon(
            [
                (x - width, y + arc),
                (x, y - (0.6 + 1.7 * u * z)),
                (x + width * 0.71, y - arc * 0.6),
                (x - width * 0.15, y + 0.35 + 2.2 * z),
            ],
            alpha(color, opacity),
        )
    sunset = fade((horizon + 94 - sy) / 117)
    if sunset > 0.001:
        c.glow(sx, horizon + 147, 382, 271, "ff9c50", 86 * sunset)
        shimmer(c, sx, horizon + 2, 267, 455, "ffe590", t, 1.2 * sunset, 241)
    if n > 0.3:
        shimmer(c, mx, horizon + 1, 174, 547, "c0e5e2", t, 0.54 * fade((n - 0.31) / 0.53), 167, 15)
    for j in range(13):
        xx = (j * 257 - t * drift * 0.25) % (WIDTH + 90) - 42
        yy = horizon + 3 + ((j * 19) % 27)
        c.line([(xx, yy), (xx + 40 + j % 5 * 8, yy)], alpha(pale, 34 + 12 * (j % 3)), 1.0)


def crag(c, x, y, s, night, seed, span=405):
    """A rocky islet with a lit ridge and three planes of rock."""
    rng = random.Random(seed)
    lev = c.place(x, y, s)
    face = mix("4d465a", "0b2134", night)
    side = mix("232d41", "071929", night)
    top = mix("96675e", "20445a", night)
    rim = mix("ec9a63", "518092", night)
    coords = []
    for i in range(19):
        u = i / 18
        h = (sin(u * pi) ** 0.58) * 70 * (0.76 + rng.random() * 0.4)
        if 0.39 < u < 0.6:
            h = 73 + rng.random() * 3
        coords.append((span * (u - 0.5) * 2, -h))
    lev.poly(coords + [(span * 0.92, 3), (-span * 0.95, 7)], face)
    for i in range(18):
        a, b = coords[i], coords[i + 1]
        mid = ((a[0] + b[0]) / 2 + 15 * rng.random(), (a[1] + b[1]) * 0.27)
        if i % 3 != 2:
            lev.poly([a, b, mid, (a[0] + 8, a[1] * 0.48)], top if i % 2 == 0 else side)
        lev.poly([b, (b[0] + 12, 0), (a[0] + 18, 0), mid], side)
        lev.line([a, b], alpha(rim, 127), 1.7)
    # Silhouette of low plants on the ridge.
    for i in range(162):
        a = rng.randrange(2, 17)
        if a in (8, 9, 10):
            continue
        left, right = coords[a], coords[a + 1]
        u = rng.random()
        xx = left[0] * (1 - u) + right[0] * u
        yy = left[1] * (1 - u) + right[1] * u
        h = rng.random() ** 2 * 18 + 3
        lev.poly([(xx - 1.4, yy + 2), (xx - 1, yy - h), (xx + 4.5, yy + 2)], face)
    for i in range(48):
        xx = (rng.random() - 0.5) * span * 2.16
        y0 = rng.random() ** 3 * 22 - 2
        w = rng.random() * 26 + 5
        lev.poly(
            [
                (xx - w, y0),
                (xx - w * 0.56, y0 - w * 0.35),
                (xx + w * 0.56, y0 - w * 0.23),
                (xx + w, y0 + 0.8),
            ],
            side if i % 6 else face,
        )
        if i % 3 == 0:
            lev.line([(xx - w * 0.6, y0 + 2), (xx + w * 1.4, y0 + 2)], alpha("a3d8db", 117), 1.35)


def beacon(c, x, y, s, t, n, f, phase=0.0):
    m = c.place(x, y, s)
    # Close rocks partly obscure the water-level reflection.
    a = 0.69 * t + phase
    dusk = fade((n - 0.115) / 0.29)
    bulb = -263
    main = mix("ffe4b0", "a0c7c9", n)
    center = mix("d39b82", "486982", n)
    edge = mix("84616a", "1d3954", n)
    dark = mix("2e2939", "0a182d", n)
    red = mix("c84b38", "9e3937", n)
    rline = mix("ffb371", "f1845a", n)
    if dusk > 0.001:
        # Travelling light cone. Its opening changes as the lamp points at the viewer.
        dx = cos(a)
        strength = (0.45 + 0.55 * ((1 + sin(a)) * 0.5)) * dusk
        ang = 0.11 + 0.10 * sin(a)
        length = 1550
        h = (0.102 + 0.035 * abs(dx)) * length
        tip = y + bulb * s
        k = 0.50
        cone = Image.new("L", (800, 450), 0)
        course = [
            (x - 2 * s, tip - 5 * s),
            (x + dx * length, tip + ang * length - h),
            (x + dx * length, tip + ang * length + h),
            (x + 2 * s, tip + 5 * s),
        ]
        ImageDraw.Draw(cone).polygon([(round(q * k), round(w * k)) for q, w in course], fill=255)
        cone = cone.filter(ImageFilter.GaussianBlur(2.2))
        xx = np.arange(800) / k
        u = np.clip((xx - x) * np.sign(dx) / max(30.0, abs(dx) * length), 0, 1)
        line = Image.fromarray(np.rint(((1.0 - u) ** 1.8) * 127.0 * strength).astype(np.uint8)[None])
        mask = ImageChops.multiply(cone, line.resize(cone.size, Image.Resampling.NEAREST))
        c.img.paste(rgb("ffe396"), (0, 0, PW, PH), mask.resize((PW, PH), Image.Resampling.BILINEAR))
    # Keeper's hut and a pitched, terracotta roof.
    for x0, w, h in [(-115, 69, 43), (28, 85, 49)]:
        m.box(x0, -h, w, h, center)
        m.poly([(x0, -h), (x0 + 18, -h - 24), (x0 + 36, -h), (x0 + 36, 0), (x0, 0)], main)
        m.poly([(x0 + 18, -h - 24), (x0 + w - 11, -h - 24), (x0 + w + 6, -h), (x0 + 34, -h)], dark)
        m.line([(x0 - 5, -h), (x0 + 17, -h - 25), (x0 + w - 10, -h - 25), (x0 + w + 5, -h + 1)], red, 6)
        m.box(x0 + 7, -26, 12, 26, dark)
        for xx in (x0 + 28, x0 + 49):
            m.box(xx, -33, 9, 15, dark)
            m.box(xx + 2, -31, 5, 9, mix("6c747e", "ffce74", dusk))
            m.glow(xx + 4, -26, 17, 21, "ffab48", 95 * dusk)
        m.box(x0 + 44, -h - 31, 8, 19, dark)
    # Tapered, faceted tower, two signal-red bands and cast-metal gallery.
    m.poly([(-40, 1), (-23, -224), (23, -224), (40, 1)], main)
    m.poly([(-5, 0), (0, -224), (23, -224), (40, 0)], center)
    m.poly([(19, 0), (14, -224), (23, -224), (40, 0)], edge)
    for v in (60, 156):
        w = 40 - v / 13
        z = 30
        m.poly([(-w, -v), (w, -v), (w - 2.5, -v - z), (-w + 2.5, -v - z)], red)
        m.poly([(-v * 0.011, -v), (w, -v), (w - 2.5, -v - z), (-v * 0.011, -v - z)], alpha(dark, 98))
        m.line([(-w, -v - z), (0.5, -v - z)], alpha(rline, 126), 1.4)
    m.poly([(-39, 0), (-24, -224), (-18, -224), (-33, 0)], alpha("fff5ca", 86))
    m.box(-43, -14, 86, 16, dark)
    m.box(-19, -37, 19, 37, dark)
    m.box(-16, -33, 11, 25, edge)
    for h in (108, 196):
        m.box(-13, -h - 10, 10, 21, dark)
        m.box(-11, -h - 7, 6, 13, mix("3c586b", "ffdb8e", dusk))
        m.glow(-8, -h, 13, 25, "ffba63", 76 * dusk)
        m.line([(-15, -h + 10), (0, -h + 10)], edge, 2.5)
    m.poly([(-21, -215), (-36, -229), (-36, -237), (36, -237), (36, -229), (21, -215)], dark)
    m.box(-40, -238, 80, 6, red)
    for xx in range(-36, 37, 8):
        m.line([(xx, -238), (xx, -254)], dark, 1.4)
    m.line([(-37, -253), (37, -253)], dark, 1.8)
    m.box(-19, -282, 38, 43, dark)
    m.box(-16, -279, 32, 35, mix("e7a860", "fff3ab", dusk))
    for xx in (-17, -6, 8, 17):
        m.line([(xx, -282), (xx, -239)], dark, 2.0)
    m.poly([(-28, -282), (-21, -287), (-8, -301), (8, -301), (21, -287), (28, -282)], red)
    m.poly([(-2, -301), (8, -301), (21, -287), (28, -282), (6, -282)], alpha(dark, 130))
    m.box(-27, -284, 54, 4, dark)
    m.line([(0, -300), (0, -326)], dark, 2.3)
    m.circle(0, -317, 3, rline)
    m.line([(-13, -311), (15, -311)], dark, 1.6)
    m.poly([(19, -311), (9, -315), (9, -307)], dark)
    m.glow(0, bulb, 89, 86, "ffd065", 150 * dusk)
    m.glow(0, bulb, 53, 47, "ffdd7c", 235 * dusk)
    m.circle(0, bulb, 6.5, alpha("fffdda", 245 * dusk))
    flash = max(0, sin(a)) ** 20 * dusk
    if flash > 0.02:
        m.glow(0, bulb, 249, 19, "fff2c5", 145 * flash)
        m.glow(0, bulb, 22, 134, "fff7b0", 108 * flash)


def gull(c, x, y, s, t, offset, n):
    beat = sin(t * 4.7 + offset * 9)
    sweep = sin(0.64 * t + offset * 4) * 0.45
    a = c.place(x, y, s, sweep * 0.42)
    col = mix("343c53", "132541", n)
    for side in (-1, 1):
        z = side
        lift = 19 * beat - 4 + z * sweep * 10
        a.poly(
            [
                (0, 1),
                (8 * z, lift * 0.59 - 3),
                (19 * z, lift - 4),
                (38 * z, lift - 7 + beat * 6),
                (25 * z, lift + beat * 4),
                (17 * z, lift * 0.8 + 1),
                (3 * z, 4),
            ],
            col,
        )
        a.line([(3 * z, 0.6), (16 * z, lift * 0.8 - 3), (26 * z, lift - 5)], alpha("ffdab0", 125), 1.0)
    a.poly([(-6, 2), (1, -0.7), (9, 3), (1, 4)], col)
    a.circle(4, 1.6, 2.1, col)


def vessel(c, x, y, s, t, n, speed=1.0, yaw=0.0, phase=0.0, turn=False):
    """A rigid rolling hull, flexible pennant, rising exhaust and expanding wake."""
    heave = s * (3.55 * sin(2 * pi * t * 0.47 + phase) + 1.53 * sin(2 * pi * t * 0.81 - 0.84))
    roll = 0.022 * sin(t * 2.94 + phase + 0.6) + 0.012 * sin(3.39 * t + 0.4) + yaw
    y += heave
    d = c.place(x, y, s, roll)
    ink = mix("192b3b", "071829", n)
    red = mix("e8553b", "c8322e", n)
    shade = mix("9c302c", "661f2b", n)
    gold = mix("ffc873", "fbac5c", n)
    cabin = mix("fff3d1", "bfd2d0", n)
    cabshade = mix("daac8d", "547386", n)
    deck = mix("35666e", "244963", n)
    lamp = mix("497686", "ffdb83", fade((n - 0.065) * 3.8))
    twilight = fade((n - 0.10) * 4.2)
    # Reflected colour breaks into narrow, irregular strips and fades with depth.
    for i in range(31):
        u = i / 31
        offset = sin(t * 2.7 + u * 28) * 13 + sin(t * 2.21 + u * 51) * 9
        width = 102 * (1 - u * 0.62) * (1 + 0.13 * cos(u * 55 + t * 2.7))
        d.line(
            [(-width + offset, 7 + 95 * u * u), (width + offset, 7 + 95 * u * u)],
            alpha(shade if i % 4 else red, (1 - u) ** 1.5 * 174),
            1.6 + 2.8 * u,
        )
    shimmer(c, x - 20 * s, y + 4 * s, 42 * s, 137 * s, gold, t, 0.74 * twilight, 49, 12)
    for i in range(0 if turn else 44):
        u = (i * 0.377 + t * 0.39) % 1.0
        z = i * 0.74
        xx = -80 - u * 490 * speed
        yy = 7 + u * (16 + 23 * sin(z)) + cos(z + t * 3) * 2
        r = (3 + 15 * u) * (0.7 + 0.38 * sin(z * 31))
        d.line([(xx - r, yy), (xx + r, yy + 1)], alpha("a9e4e0", (1 - u) ** 0.6 * 153 * speed), 1.6)
    for j in range(0 if turn else 4):
        coords = []
        for i in range(30):
            u = i / 29
            zz = (u - 0.42) * 3.1
            coords.append(
                (-78 - u * 418 * speed, 5 + 5 * j + u * 44 + j * 8 * u + 3.5 * sin(7 * zz + t * 1.2 + j))
            )
        d.line(coords, alpha("95cad5", 81 * speed), 2.3 - j * 0.3)
    # Mast, stays and signal pennant.
    d.line([(-30, -25), (-22, -161)], ink, 3.1)
    d.line([(-27, -25), (-20, -151)], gold, 1.1)
    d.line([(-22, -144), (100, -47)], ink, 1.35)
    d.line([(-22, -144), (-111, -35)], ink, 1.2)
    d.line([(-46, -125), (3, -125)], ink, 2.6)
    d.line([(-45, -125), (-23, -132), (2, -125)], ink, 0.8)
    d.circle(-22, -160, 2.5, "fff0be")
    flag = []
    for i in range(17):
        u = i / 16
        flag.append((-21 - 45 * u, -157 + sin(t * 7.4 - u * 9) * 5 * u + 3 * u))
    under = [(p[0], p[1] + 13 * (1 - k / 16)) for k, p in enumerate(flag)]
    d.poly(flag + under[::-1], red)
    d.line(flag, "ffd7a0", 0.92)
    # Stern rails and net winch.
    d.line([(-106, -30), (-107, -58), (-60, -58), (-55, -34)], ink, 2.8)
    d.line([(-84, -58), (-84, -33)], ink, 2)
    d.line([(-108, -58), (-65, -58)], cabshade, 1.5)
    d.box(-96, -48, 25, 14, deck)
    for q in range(-92, -73, 5):
        d.line([(q, -47), (q, -35)], gold, 1.2)
    d.box(-57, -105, 12, 28, ink)
    d.box(-58, -107, 15, 6, shade)
    for j in range(10):
        u = (t * 0.43 + j * 0.1) % 1
        v = -112 - u * (16 + 33 * speed) + 4 * sin(t * 2 + j)
        xx = -49 - 95 * speed * u - 6 * u
        d.circle(xx, v, 1 + 6 * u, alpha("b1bdc5", 53 * (1 - u) * speed))
    # Cabin and wheelhouse frame.
    d.poly([(-62, -35), (-56, -84), (3, -84), (17, -43), (16, -32)], cabshade)
    d.poly([(-38, -35), (-36, -81), (5, -81), (16, -38)], cabin)
    d.poly([(-37, -78), (-11, -78), (-9, -57), (-39, -57)], ink)
    d.poly([(-6, -78), (3, -78), (10, -57), (-5, -57)], ink)
    d.poly([(-34, -75), (-15, -75), (-13, -60), (-36, -60)], lamp)
    d.poly([(-4, -75), (1, -75), (7, -60), (-2, -60)], lamp)
    d.line([(-24, -75), (-25, -60)], ink, 2.1)
    d.line([(-38, -52), (12, -52)], deck, 2.4)
    d.box(-55, -77, 13, 39, deck)
    d.box(-52, -73, 7, 13, ink)
    d.poly([(-64, -84), (-59, -89), (6, -89), (14, -82), (-63, -82)], deck)
    d.line([(-63, -87), (7, -87)], cabin, 2.6)
    d.box(-25, -94, 7, 6, ink)
    d.line([(-60, -48), (12, -48)], gold, 1.2)
    d.line([(38, -30), (37, -67), (88, -73), (111, -72), (113, -54)], ink, 2.3)
    d.line([(36, -67), (89, -73), (110, -72)], cabin, 1.3)
    d.line([(84, -72), (86, -41)], ink, 2.3)
    d.box(18, -50, 27, 12, shade)
    for j in range(3):
        d.line([(22 + j * 6, -50), (23 + j * 6, -43)], gold, 2.0)
    # Deck, lower hull, stripe and thruster shadow.
    d.poly(
        [
            (-122, -43),
            (-78, -39),
            (23, -40),
            (83, -47),
            (127, -62),
            (112, -32),
            (96, -11),
            (69, 2),
            (-82, 3),
            (-111, -11),
        ],
        ink,
    )
    d.poly(
        [
            (-119, -42),
            (-80, -35),
            (22, -36),
            (85, -45),
            (124, -58),
            (105, -26),
            (84, -9),
            (46, 0),
            (-80, 0),
            (-108, -13),
        ],
        red,
    )
    d.poly(
        [
            (-114, -23),
            (-52, -17),
            (23, -19),
            (88, -26),
            (117, -45),
            (109, -28),
            (86, -8),
            (45, 1),
            (-77, 2),
            (-104, -9),
        ],
        shade,
    )
    d.poly(
        [
            (-118, -38),
            (-75, -33),
            (23, -34),
            (81, -42),
            (122, -54),
            (118, -47),
            (75, -35),
            (17, -28),
            (-73, -27),
            (-116, -33),
        ],
        cabin,
    )
    d.line([(-123, -44), (-77, -39), (23, -40), (83, -47), (125, -61)], ink, 3.2)
    d.line([(-107, -39), (-78, -36), (3, -37)], gold, 1.3)
    d.line([(-82, -6), (37, -6), (79, -12), (100, -22)], alpha("fc7751", 117), 1.35)
    d.line([(44, -23), (64, -25)], cabin, 2.4)
    d.line([(50, -20), (60, -21)], cabin, 1.0)
    # Small round life ring and rubber fenders.
    for xx, yy in [(-81, -29), (21, -29)]:
        d.line([(xx, -41), (xx - 1, yy)], ink, 2)
        d.circle(xx, yy, 9, ink)
        d.circle(xx, yy, 4, shade)
        d.line([(xx - 7, yy - 4), (xx - 3, yy - 7)], cabshade, 1.1)
    d.circle(-44, -39, 12, ink)
    d.circle(-44, -39, 11, cabin)
    d.circle(-44, -39, 5, deck)
    for j in range(4):
        q = 0.78 + j * pi / 2
        d.line([(-44 + 6 * cos(q), -39 + 6 * sin(q)), (-44 + 11 * cos(q), -39 + 11 * sin(q))], red, 3.6)
    d.glow(-20, -67, 41, 39, "ffaf51", 102 * twilight)
    d.glow(110, -70, 26, 24, "ffc864", 190 * twilight)
    d.circle(110, -70, 2.5, "fff3cd")
    d.glow(-22, -160, 13, 13, "ffd25e", 125 * twilight)
    d.line([(-102, 2), (-28, 3), (57, 0), (92, -8)], alpha("efefd6", 152), 1.6)
    # Spray particles are launched from the bow and fall under gravity in local space.
    for j in range(51):
        u = (j * 0.618 + t * (1.48 + 0.29 * sin(j * 0.65))) % 1
        v0 = (17 + 32 * (0.5 + 0.5 * sin(j * 4.45))) * speed
        yy = -8 - v0 * u + (v0 + 17) * u * u
        xx = 86 + (18 + 7 * cos(j)) * (1 - u) - 55 * u + 8 * sin(12 * j)
        if yy < 8:
            d.circle(
                xx, yy, 0.42 + 1.5 * (0.5 + 0.5 * sin(j * 34 + 2)), alpha("effff5", 195 * (1 - u) * speed)
            )
    for j in range(23):
        u = (j * 0.387 + t * 0.51) % 1
        xx = 108 - 218 * u
        yy = 4 - 10 * (1 - u) ** 6 + 2.2 * sin(t * 3.7 + u * 24)
        d.line([(xx - 5, yy), (xx + 7, yy - 1.2)], alpha("c9e9e1", 75 + 87 * speed), 1.5)


def neighborhood(c, x, y, span, avg, t, n, seed, density=1):
    """Shingles, chimneys and warm, reflected windows on a sloped shore."""
    rng = random.Random(seed)
    shade = mix("3d4756", "0b2136", n)
    glints = []
    for layer in range(3):
        width = avg * (0.42 + 0.28 * layer)
        left = x - span * 0.50 - 18
        for i in range(int(span / width * 1.28)):
            w = width * rng.uniform(0.68, 1.25)
            center = left + w * 0.50
            z = clamp(1 - abs(x - center) / (span * 0.56))
            s = 0.48 + 0.62 * z
            h = w * (0.47 + rng.random() * 0.49) * s
            level = y - width * 0.51 - (2 - layer) * avg * z * 0.61 - 10 * sin(center * 0.014)
            if center < -150 or center > 1750 or center > x + span * 0.53:
                left += w
                continue
            roof = rng.uniform(0.29, 0.49) * w
            wall = mix(
                rng.choice(("e4b091", "6d8790", "c78362", "c9b59a", "a6a5a2")),
                shade,
                0.49 + 0.17 * rng.random() - 0.06 * layer,
            )
            edge = mix(wall, shade, 0.56)
            shingle = mix("8a352f", "142436", 0.36 + 0.27 * rng.random())
            b = c.place(left, level)
            b.box(0, -h, w, h + (y - level) - 2, edge)
            b.poly(
                [(0, 0), (0, -h), (0.24 * w, -h - roof), (0.48 * w, -h), (0.48 * w, 22), (0, 22)], wall
            )
            b.poly([(0.24 * w, -h - roof), (0.8 * w, -h - roof), (1.05 * w, -h), (0.46 * w, -h)], shingle)
            b.line(
                [(-1, -h), (0.24 * w, -h - roof), (0.8 * w, -h - roof), (w, -h)], alpha("fbca85", 88), 1.7
            )
            b.line([(0.24 * w, -h - roof), (0.5 * w, -h + 1.5)], shade, 2.2)
            if rng.random() < 0.57:
                b.box(0.64 * w, -h - roof - 6, 0.105 * w, 0.30 * w, shade)
            for j in range(3):
                bright = rng.random() < density * (0.48 + 0.16 * layer)
                window_x = (0.13 + 0.31 * j) * w
                window_y = -h + 5
                threshold = rng.uniform(35, 57)
                light = fade((t - threshold) * 3.0) if seed != 411 else 1.0
                if layer == 0:
                    light = max(light, 0.54)
                if bright and light > 0:
                    col = mix("0d2e43", rng.choice(("ffcc85", "ffe6a6", "f6a152")), light)
                    b.box(window_x, window_y, 0.107 * w, 0.167 * w, col)
                    if layer > 0:
                        b.glow(
                            window_x + 0.04 * w,
                            window_y + 0.07 * w,
                            0.32 * w,
                            0.40 * w,
                            "ffb251",
                            103 * light,
                        )
                    if j < 2:
                        glints.append((left + window_x, light, layer))
                else:
                    # Advance the palette generator consistently so geometry cannot pop over time.
                    if bright:
                        rng.choice(("ffcc85", "ffe6a6", "f6a152"))
                    b.box(window_x, window_y, 0.10 * w, 0.175 * w, shade)
            left += w
    c.polygon(
        [
            (x - span * 0.63, y - 3),
            (x - span * 0.49, y - 27),
            (x, y - 38),
            (x + span * 0.53, y - 27),
            (x + span * 0.61, y - 4),
            (x + span * 0.51, y + 8),
            (x - span * 0.54, y + 7),
        ],
        shade,
    )
    c.line([(x - span * 0.53, y - 7), (x + span * 0.53, y - 7)], alpha("abc6bb", 102), 1.6)
    for i, (xx, power, layer) in enumerate(glints):
        if i % 2 == 0 or layer == 2:
            shimmer(
                c, xx, y + 5, avg * 0.47, avg * (0.64 + layer * 0.71), "ffba5d", t, 0.47 * power, 31, xx
            )
    for i in range(11):
        xx = x + span * (i / 10 - 0.5)
        c.oval(xx, y - 16, 2, 2, "ffce82")
        c.glow(xx, y - 16, 15, 12, "ffec9e", 92)


def pier(c, x, y, s, side, t, n):
    """Timber jetty, coiled lines and a modest harbour lantern."""
    postcolor = mix("2b2734", "07182b", n)
    wood = mix("4d3741", "142338", n)
    warm = mix("925046", "47373b", n)
    d = c.place(x, y, s)

    def points(p):
        return [(a * side, b) for a, b in p]

    def path(p, col, w=1):
        d.line(points(p), col, w)

    def face(p, col):
        d.poly(points(p), col)

    for i in range(9):
        xx = i * 102
        yy = i * (-4)
        h = 123 - 2 * i
        path([(xx - 11, yy), (xx + 121, yy + h - 24)], postcolor, 13)
        path([(xx + 105, yy - 5), (xx + 13, yy + h - 12)], wood, 8)
        face([(xx - 9, yy - 29), (xx + 8, yy - 30), (xx + 7, yy + h), (xx - 10, yy + h + 3)], postcolor)
        path([(xx + 4, yy + 24), (xx + 4, yy + h - 2)], warm, 2.2)
        d.c.oval(x + xx * s * side, y + (yy + h + 5) * s, 24 * s, 2 * s, alpha("77a1b2", 116))
        path([(xx - 6, yy + h), (xx - 8, yy + h + 60)], alpha(postcolor, 170), 12)
    face([(-20, -10), (892, -44), (889, -24), (-21, 14)], wood)
    face([(-20, -10), (28, -32), (898, -57), (892, -43)], warm)
    path([(-20, -10), (889, -44)], alpha("ffcd89", 105), 2.0)
    path([(-20, 11), (878, -26)], postcolor, 4.0)
    for i in range(52):
        xx = i * 17
        path([(xx, -11 - xx * 0.038), (xx + 23, -29 - xx * 0.03)], alpha(postcolor, 130), 1.0)
    for i in range(7):
        xx = i * 135
        yy = -i * 5
        face([(xx - 15, yy - 55), (xx + 10, yy - 56), (xx + 12, yy + 27), (xx - 15, yy + 31)], postcolor)
        path([(xx - 13, yy - 56), (xx + 10, yy - 58)], warm, 4)
        for j in range(4):
            path(
                [(xx - 18, yy - 27 + j * 4), (xx + 12, yy - 29 + j * 3)], mix("b3956d", "82684f", n), 2.3
            )
        if i < 6:
            cord = [(xx + q * 9, yy - 20 + 21 * sin(pi * q / 15) - q * 0.33) for q in range(16)]
            path(cord, postcolor, 3.6)
    xx = side * 188
    d.box(xx - 5, -245, 10, 213, postcolor)
    d.line([(xx, -238), (xx - 45 * side, -262), (xx - 82 * side, -262)], postcolor, 7.2)
    d.line([(xx, -205), (xx - 48 * side, -259)], postcolor, 4.1)
    d.line([(xx - 77 * side, -262), (xx - 77 * side, -235)], postcolor, 3.8)
    cx = xx - 77 * side
    d.poly([(cx - 21, -224), (cx - 7, -238), (cx + 7, -238), (cx + 21, -224)], postcolor)
    d.box(cx - 12, -223, 24, 26, "ffca78")
    d.box(cx - 16, -199, 32, 5, postcolor)
    for k in (-12, -5, 12):
        d.line([(cx + k, -226), (cx + k, -199)], postcolor, 2.3)
    d.glow(cx, -212, 89, 94, "ffbe67", 117 + 10 * cos(t * 3))
    d.glow(cx, -212, 35, 38, "ffe2a4", 208)
    shimmer(c, x + cx * s, y + 54 * s, 103 * s, 227 * s, "ffbc62", t, 0.67, 113)


def pine(c, x, y, size, col, phase=0):
    a = c.place(x, y, size)
    a.box(-2, -77, 4, 80, col)
    for i in range(7):
        h = 102 - 10 * i
        w = 9 + i * 3.2
        a.poly(
            [
                (-w, -h + 28),
                (0, -h - 7),
                (w, -h + 28),
                (6, -h + 25),
                (w * 0.62, -h + 32),
                (-w * 0.68, -h + 30),
                (-4, -h + 25),
            ],
            col,
        )


def near_shore(c, t, dx, side, n):
    dark = mix("0e2838", "061421", n)
    middle = mix("314252", "0d2433", n)
    b = c.place(dx, 908, 1.0)
    b.a = 1.0
    b.xy = lambda x, y: (dx + x * side, 908 + y)
    b.poly([(-3, 0), (0, -227), (114, -182), (207, -130), (259, -73), (377, 0)], dark)
    for j in range(18):
        x = j * 18
        y = -190 + 193 * (x / 340) ** 1.32
        b.poly(
            [
                (x - 32, y + 30),
                (x - 18, y - 9),
                (x + 29, y + 2),
                (x + 67, y + 37),
                (x + 35, 4),
                (x - 17, 0),
            ],
            dark,
        )
        b.poly([(x - 15, y + 1), (x + 13, y + 8), (x + 28, y + 28), (x - 1, y + 14)], alpha(middle, 188))
        b.line([(x - 22, y - 2), (x + 10, y), (x + 31, y + 5)], alpha("abb2ab", 63), 1.1)
    for i in range(106):
        x = i * 1.84
        y = -166 + 119 * (x / 221) ** 1.37
        h = 93 * (0.2 + 0.8 * (0.5 + 0.5 * sin(i * 5.69)))
        sway = h * 0.31 * sin(t * 1.78 + x * 0.006) + 10 * sin(i)
        b.line(
            [(x, y + 5), (x + sway * 0.52, y - h * 0.68), (x + 1.2 * sway, y - h)],
            dark if i % 3 else middle,
            1 + 1.5 * (i % 2),
        )
        if i % 7 == 0:
            b.line([(x + 1.2 * sway, y - h), (x + 1.51 * sway, y - h * 1.19)], middle, 4.0)


def heading(f):
    return 60 + 1045 * f, 751 - 252 * fade(f), 0.88 - 0.43 * f


def turning_wake(c, t, n, f):
    for side in (-1, 1):
        for path in range(3):
            points = []
            for i in range(54):
                d = i / 53
                x, y, s = heading(f - 0.47 * d)
                x -= 92 * s
                y += side * (2 + 41 * d**0.8 + path * 7 * d) + sin(26 * d + t * 0.8 + path * 1.4) * 2.2
                points.append((x, y))
                if i > 0:
                    c.line(points[-2:], alpha("aecfcf", (1 - d) * 121 / (1.0 + path)), 1.85 - 1.1 * d)
    for i, (v, b, r, q, u) in enumerate(SPARKLE[:154]):
        d = (v + t * 0.185) % 1
        x, y, s = heading(f - 0.47 * d)
        x -= s * (66 + 44 * b)
        y += (b - 0.5) * (6 + 65 * d) + 4 * cos(t * 2 + q * 7)
        c.line([(x - r * 12, y), (x + r * 8, y - 0.8)], alpha("c1e3e4", (1 - d) ** 1.5 * 98), 1.2)


def buoy(c, x, y, s, t, n):
    d = c.place(x, y + 4 * sin(2.34 * t), s, 0.073 * sin(2.53 * t - 0.8))
    d.line([(-23, 7), (19, 7)], alpha("a0c4cd", 189), 2.2)
    d.poly([(-15, 5), (-20, -9), (-9, -15), (-4, -42), (5, -42), (10, -13), (18, -8), (14, 5)], "a73233")
    d.box(-9, -27, 18, 9, "e2ddb9")
    d.line([(-6, -42), (0, -55), (6, -42)], "102438", 2.4)
    d.box(-4, -60, 8, 8, "f6aa60")
    light = fade((sin(t * 3.8) + 0.3) * 1.4)
    d.glow(0, -58, 39, 43, "ff5d2f", 175 * light)
    d.circle(0, -58, 3.3, alpha("fff9db", light * 255))
    d.line([(-18, 1), (14, 2)], "14283b", 3)
    shimmer(c, x, y + 10, 25 * s, 73 * s, "fc7739", t, 0.65 * light, 49)


def meteor(c, t):
    p = (t - 42.3) / 1.35
    if 0 < p < 1:
        x = 820 - 275 * p
        y = 15 + 121 * p
        brightness = sin(pi * p) ** 1.4
        for k in range(31):
            c.line(
                [(x + 2.3 * k, y - 1.01 * k), (x + 2.3 * (k + 1), y - 1.01 * (k + 1))],
                alpha("ecf5e7", 207 * brightness * (1 - k / 31) ** 1.6),
                1.3,
            )
        c.glow(x, y, 17, 15, "cef3ff", 133 * brightness)
        c.oval(x, y, 2.5, 2.5, alpha("f6f7db", 238 * brightness))


@lru_cache(maxsize=1)
def edge_tone():
    x = np.linspace(-1, 1, OUT[0], dtype=np.float32)
    y = np.linspace(-1, 1, OUT[1], dtype=np.float32)
    mask = (x[None] ** 2 + y[:, None] ** 2) ** 1.8 * 14
    return Image.fromarray(mask.astype(np.uint8))


def title_card(c, scene, t, f):
    # The film remains clearly marked even when played apart from its accompanying notes.
    white = "f9f4df"
    d = c.place(54, 50)
    d.box(-14, -15, 30, 30, alpha("0d1b29", 123))
    d.line([(-5, -9), (-9, -9), (-9, 9), (-5, 9)], white, 1.8)
    d.line([(6, -9), (10, -9), (10, 9), (6, 9)], white, 1.8)
    d.line([(-8, 0), (10, 0)], white, 1.5)
    c.text("镜序   /   本地合成测试", 81, 50, 20, alpha("fff9e9", 235), kind="strong", anchor="lm")
    c.text(
        "OFFLINE   %02d/05" % (scene + 1), 1558, 50, 17, alpha("f5f6f9", 197), kind="mono", anchor="rm"
    )
    if scene == 0:
        a = fade((t - 0.35) / 1.08) * (1.0 - fade((t - 3.67) / 1.17))
        if a > 0.003:
            y = 161 + 18 * (1 - a)
            c.glow(782, y, 452, 157, "243550", 83 * a)
            c.text("潮", 704, y, 129, alpha(white, a * 255), kind="title")
            c.text("线", 858, y, 129, alpha(white, a * 255), kind="title")
            c.text("T  I  D  E  L  I  N  E", 781, y + 101, 18, alpha(white, a * 247), kind="mono")
            c.line([(583, y + 101), (630, y + 101)], alpha(white, 202 * a), 1.2)
            c.line([(931, y + 101), (978, y + 101)], alpha(white, 202 * a), 1.2)
    if scene == 4:
        a = fade((t - 56.0) / 1.2)
        if a > 0.005:
            c.text("归 航", 668, 152, 72, alpha(white, a * 229), kind="title")
            c.text(
                "T I D E L I N E    /    J I N G X U", 671, 214, 14, alpha("efd8a8", a * 232), kind="mono"
            )
            c.line([(552, 188), (784, 188)], alpha("f7df9d", 136 * a), 0.85)


def frame(scene, step):
    assert 0 <= scene < 5 and 0 <= step < DURATIONS[scene] * 24
    f = step / (DURATIONS[scene] * 24 - 1)
    t = STARTS[scene] + step / 24
    n = NIGHT[scene] + (NIGHT[scene + 1] - NIGHT[scene]) * f
    h = HORIZONS[scene] + round(3 * sin(0.42 * t))
    c = Canvas()
    sx, sy, mx = sky(c, scene, t, f, n, h)
    coastline(c, scene, t, f, n, h)
    sea(c, scene, t, f, n, h, sx, sy, mx)
    if scene == 3:
        meteor(c, t)
        for i in range(66):
            pine(
                c,
                887 - 51 * f + i * 13.5,
                h + 15 + 6 * cos(i),
                0.30 + 0.31 * (0.5 + 0.5 * cos(i * 42)),
                mix("234558", "113247", n),
            )
        neighborhood(c, 1280 - 51 * f, h + 66, 973, 40, t, n, 411, 0.88)
    if scene == 4:
        for i in range(49):
            pine(
                c,
                945 - 34 * f + i * 16,
                h + 74 + 7 * cos(i),
                0.50 + 0.56 * (0.5 + 0.5 * sin(i * 43)),
                mix("203d52", "182f48", n),
            )
        neighborhood(c, 1223 - 34 * f, h + 132, 949, 76, t, n, 833, 0.88)
    tower_x = (1290 - 70 * f, 1730 - 726 * f, 1100 - 56 * f, 344 + 44 * f, 296 + 29 * f)[scene]
    tower_y = (507, 475, 665, 366, 505)[scene]
    s = (0.62, 0.79, 1.38, 0.39, 0.49)[scene]
    crag(c, tower_x, tower_y, s, n, 512)
    beacon(c, tower_x, tower_y - s * 73, s, t, n, f)
    if n > 0.2:
        shimmer(c, tower_x, tower_y + 9, 151 * s, 300 * s, "ffc774", t, 0.49, 127)
    bx = (218 + 656 * f, 632 + 165 * f, 68 + 805 * f, 60 + 1045 * f, 86 + 835 * (1 - (1 - f) ** 2.4))[
        scene
    ]
    by = (673 + 3 * f, 664 + 6 * f, 749 - 9 * f, 751 - 252 * fade(f), 730 - 12 * f)[scene]
    sc = (0.94 + 0.23 * f, 2.03 + 0.33 * fade(f), 0.77, 0.88 - 0.43 * f, 1.02 + 0.05 * f)[scene]
    if scene == 1:
        buoy(c, 1434 - f * 1409, 485, 0.85, t, n)
    if scene == 3:
        turning_wake(c, t, n, f)
        buoy(c, 745 - 38 * f, 497, 0.47, t, n)
        buoy(c, 1417 - 24 * f, 618, 0.68, t + 0.8, n)
    vessel(
        c,
        bx,
        by,
        sc,
        t,
        n,
        max(0.01, (1 - f) ** 1.4) if scene == 4 else 1.0,
        yaw=-0.038 * sin(f * pi) if scene == 3 else 0.0,
        turn=scene == 3,
    )
    for i in range((4, 3, 4, 0, 0)[scene]):
        gx = (1351, 210, 630)[scene] + i * 81 - (555, -455, 631)[scene] * f
        gy = (104, 158, 157)[scene] + i * 18 + cos(0.87 * t + i * 0.5) * 23
        gull(c, gx, gy, (0.24, 0.66, 0.36)[scene] + (i % 3) * 0.19, t, i, n)
    if scene == 0:
        pier(c, 136 - 375 * f, 675, 0.94, -1, t, n)
    if scene == 2:
        near_shore(c, t, -67 - 39 * f, 1, n)
    if scene == 3:
        near_shore(c, t, -61 + 27 * f, 1, n)
    if scene == 4:
        pier(c, 1108 - 16 * f, 677, 1.12, 1, t, n)
    title_card(c, scene, t, f)
    output = c.img.resize(OUT, Image.Resampling.LANCZOS)
    output.paste((3, 12, 28), (0, 0, *OUT), edge_tone())
    return output
