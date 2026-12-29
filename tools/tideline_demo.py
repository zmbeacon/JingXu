"""Optional offline QA fixture. See tools/README.md. Does not need Colab or model weights."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))

from jx import FPS, RATE, media
from jx.files import exclusive, file_digest, read, require, under, write
from jx.finishing import finish
from jx.plan import get_plan, project_dir
from jx.production import Clips, produce
from jx.quality import inspect_cut
from jx.revisions import recut
from tideline_art import DURATIONS, IDS, STARTS, OUT, frame, np


def ambiance():
    """Original foley test signal. Aperiodic, filtered surf and wind. No music or voice."""
    length = RATE * sum(DURATIONS)
    rng = np.random.default_rng(7844)
    clock = np.arange(length, dtype=np.float32) / RATE

    def noise_band(size, slow, fast):
        a = rng.standard_normal(size, dtype=np.float32)
        acc = np.cumsum(np.pad(a, (slow, 1)), dtype=np.float64)

        def moving(w):
            return ((acc[slow : slow + size] - acc[slow - w : slow + size - w]) / w).astype(np.float32)

        band = moving(fast) - moving(slow)
        return band / np.std(band)

    def swell(seed):
        local = np.random.default_rng(seed)
        env = np.zeros(length, dtype=np.float32)
        t = -2.0
        while t < 60:
            start = round(t * RATE)
            end = start + round(local.uniform(3.3, 7.1) * RATE)
            q = np.linspace(0, 1, end - start, dtype=np.float32)
            profile = (1 - np.exp(-7 * q)) * np.exp(-2.8 * q) * (1 - q)
            a, b = max(0, start), min(length, end)
            env[a:b] += profile[a - start : b - start] * local.uniform(0.75, 1.7)
            t += local.uniform(2.4, 5.2)
        return env

    air = np.interp(
        clock,
        [0, 7, 15, 22, 25, 33, 39, 46, 50, 54, 60],
        [0.69, 0.8, 0.95, 1.0, 0.56, 0.7, 0.52, 0.42, 0.54, 0.38, 0.26],
    ).astype(np.float32)
    taper = np.minimum(np.clip(clock * 1.45, 0, 1), np.clip((60 - clock) / 1.55, 0, 1))
    shared = swell(420)
    center = noise_band(length, 780, 123) * (0.29 + shared * 0.44)
    center += noise_band(length, 135, 30) * (0.09 + shared * 0.35)
    tracks = []
    for j in range(2):
        pulse = 0.62 * shared + 0.47 * swell(114 + j)
        signal = noise_band(length, 496, 64) * (0.22 + 0.8 * pulse)
        signal += noise_band(length, 80, 10) * (0.07 + 0.74 * pulse)
        signal += noise_band(length, 24, 4) * (0.024 + 0.20 * pulse**1.6)
        signal += center
        # Localized splashes near the bow. A random source avoids tonal or musical content.
        for _ in range(92):
            moment = rng.uniform(0, 58.7)
            a = round(RATE * moment)
            size = round(RATE * rng.uniform(0.04, 0.47))
            q = np.linspace(0, 1, size, dtype=np.float32)
            shape = (1.0 - np.exp(-58 * q)) * np.exp(-6 * q) * (1.0 - q)
            splash = noise_band(size, 47, 7)
            signal[a : a + size] += shape * splash * rng.uniform(0.04, 0.42)
        tracks.append(signal * air * taper)
    result = np.column_stack(tracks)
    return np.rint(np.tanh(result * 0.091) * 26300).astype("<i2")


def render_shot(folder, index, sound):
    name = IDS[index]
    duration = DURATIONS[index]
    out = under(folder, name + ".mov")
    stamp = under(folder, name + ".json")
    build = file_digest(Path(__file__))[:16] + file_digest(ROOT / "tools" / "tideline_art.py")[:16]
    if stamp.is_file() and out.is_file():
        previous = read(stamp)
        require(
            previous.get("recipe") == build and previous.get("sha256") == file_digest(out),
            f"已有 {name} 素材不属于本次程序，已保留。请换用空目录。",
        )
        return out
    require(not out.exists() and not stamp.exists(), "出现同名文件，请换用空目录。")
    with tempfile.TemporaryDirectory(dir=folder, prefix="draw-") as tmp:
        tmp = Path(tmp)
        track = tmp / "surf.wav"
        with wave.open(str(track), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(sound[STARTS[index] * RATE : (STARTS[index] + duration) * RATE].tobytes())
        target = tmp / "video.mov"
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{OUT[0]}x{OUT[1]}",
            "-framerate",
            str(FPS),
            "-i",
            "pipe:0",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(track),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-threads",
            "3",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "48",
            "-c:a",
            "alac",
            "-sample_fmt",
            "s16p",
            str(target),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
            try:
                for n in range(duration * FPS):
                    picture = frame(index, n)
                    process.stdin.write(picture.tobytes())
            except BaseException:
                process.kill()
                raise
            finally:
                process.stdin.close()
            require(process.wait(timeout=90) == 0, "演示素材编码失败。")
        info = media.verify(target, duration * FPS, OUT, decode=True)
        target.replace(out)
        write(stamp, {"id": name, "sha256": file_digest(out), "recipe": build, "media": info})
    return out


def faulty_take(folder):
    source = under(folder, "beam.mov")
    alt = under(folder, "beam-initial.mov")
    if alt.is_file():
        media.verify(alt, DURATIONS[2] * FPS, OUT, decode=True)
        return
    with tempfile.TemporaryDirectory(dir=folder, prefix="fixture-") as tmp:
        dest = Path(tmp) / "fault.mov"
        # The first 21 frames are black, the last 62 are held and the first 2.7s are silent.
        media.ffmpeg(
            "-protocol_whitelist",
            media.PROTOCOLS,
            "-i",
            source,
            "-map_metadata",
            "-1",
            "-vf",
            "trim=end_frame=226,tpad=stop_mode=clone:stop=62,drawbox=t=fill:color=black:enable='lt(n,21)'",
            "-af",
            "volume=0:enable='lt(t,2.7)'",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-threads",
            "3",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "alac",
            "-sample_fmt",
            "s16p",
            dest,
        )
        media.verify(dest, DURATIONS[2] * FPS, OUT, decode=True)
        dest.replace(alt)


def render_all(folder):
    output = under(folder, "clips")
    output.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    sound = ambiance()
    for i, name in enumerate(IDS):
        result = render_shot(output, i, sound)
        print(
            "Rendered",
            name,
            "duration",
            DURATIONS[i],
            "bytes",
            result.stat().st_size,
            "elapsed",
            round(time.monotonic() - start, 1),
            flush=True,
        )
    faulty_take(output)


def sheet_data():
    prompts = [
        "落日。红色小船离开栈桥，驶向远处的灯塔。",
        "靠近船舷，红旗在风中起伏，浮标从船后掠过。",
        "灯塔的光划过渐暗的水面，月亮升起。",
        "镜头升高，船沿弧形水痕驶入港口。",
        "船在码头边减速，窗前的灯依次亮起。",
    ]
    lines = [
        [(5, 9.25, "太阳还差一点，就要碰到海了。")],
        [(1, 5, "船头向东，风从背后赶来。"), (8, 12.75, "过了最后一只浮标，天就暗了。")],
        [(1.25, 5.5, "灯塔一圈一圈地数着浪。"), (7, 10.75, "轮到这条小船了。")],
        [(0.75, 4.5, "它拐进海湾，留下半道弧。"), (6.75, 10, "尾巴慢慢散开。")],
        [(0.5, 4, "岸上的灯，比星星还低。"), (5, 8.5, "船停下了。浪还在往前走。")],
    ]
    scenes = []
    for index, name in enumerate(IDS):
        filename = "beam-initial" if index == 2 else name
        scenes.append(
            {
                "id": name,
                "seconds": DURATIONS[index],
                "prompt": prompts[index],
                "source": f"clips/{filename}.mov",
                "cues": [{"start": a, "end": b, "text": txt} for a, b, txt in lines[index]],
            }
        )
    return {
        "schema": 3,
        "title": "潮线 · 本地合成测试",
        "project": "tideline",
        "quality": "standard",
        "aspect": "landscape",
        "seconds": 60,
        "scenes": scenes,
    }


def edit(folder):
    sheet = under(folder, "project.json")
    if not sheet.exists():
        write(sheet, sheet_data())
    require(read(sheet) == sheet_data(), "制作单已被修改。请使用独立目录运行开发样片。")

    def cut(manifest):
        plan = get_plan(manifest)
        state = produce(plan, project_dir(manifest, plan), Clips(plan, base=folder))
        film = finish(manifest, plan)
        return state, film

    initial, previous = cut(sheet)
    change = recut(sheet, "beam-001", source="clips/beam.mov", write_changes=True)
    current, master = cut(Path(change["manifest"]))
    require(current["reused"] >= 4, "换片后未能复用其他镜头。")
    report = inspect_cut(
        change["manifest"], get_plan(change["manifest"]), kind="finish", compare=previous["output"]
    )
    details = read(report["report"])
    result = {
        "manifest": change["manifest"],
        "original": str(sheet),
        "previous": previous["output"],
        "video": master["output"],
        "srt": master["subtitles"],
        "before_revision": initial["revision"],
        "after_revision": current["revision"],
        "new": current["new"],
        "reused": current["reused"],
        "media": master["media"],
        "before_alerts": details["previous"]["alerts"],
        "after_alerts": details["alerts"],
        "checks": report,
    }
    write(under(folder, "results.json"), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description="开发用本地动态样片，无模型、无网络。")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--render", action="store_true", help="绘制五段动画并剪辑，约需几百 MiB 工作空间")
    ap.add_argument("--edit-only", action="store_true", help="只处理已绘制好的五段动画")
    args = ap.parse_args()
    require(args.render != args.edit_only, "请选择 --render 或 --edit-only。")
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    media.binaries()
    with exclusive(under(folder, ".tideline-test")):
        if args.render:
            render_all(folder)
        edit(folder)


if __name__ == "__main__":
    main()
