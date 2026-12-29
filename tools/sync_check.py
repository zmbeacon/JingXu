"""Track every frame across real FFmpeg trims and seams, not just the final duration.

No inference, downloaded assets or external clients. Each raw clip is a generated
calibration pattern that includes the guide overlap and H3 alignment padding.
A binary image stamp and independent, nonmusical noise markers identify time.
Only the JSON measurements survive the temporary test directory.
"""

from __future__ import annotations

import argparse
from array import array
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from collections import Counter

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))
from jx import VERSION, FPS, RATE, media
from jx.continuity import tail_pair
from jx.files import file_digest, read, require, write, now
from jx.plan import get_plan, project_dir
from jx.production import produce
from jx.quality import inspect_cut

SIZE = (320, 180)
W, H = SIZE
BURST_LENGTH = 320
OFFSET = media.SAMPLES // 2 - BURST_LENGTH
STRIPES = (b"\x23" * 16, b"\xd8" * 16)
BLANK = bytes([46]) * W
BORDER = bytes([46]) * 32
BACKGROUND = bytes([101]) * (W * H // 4) + bytes([146]) * (W * H // 4)


def picture(n, binary=False):
    require(0 <= n < 65536, "测试标记溢出。")
    value = n if binary else n ^ (n >> 1)
    code = BORDER + b"".join(STRIPES[(value >> b) & 1] for b in range(16)) + BORDER
    complement = BORDER + b"".join(STRIPES[1 - ((value >> b) & 1)] for b in range(16)) + BORDER
    x = 16 + int((W - 48) * abs((n % 145) - 72) / 72)
    row = bytes([62]) * x + bytes([204]) * 16 + bytes([62]) * (W - x - 16)
    pos = int((W - 64) * (n % FPS) / (FPS - 1))
    ruler = BORDER + bytes([172]) * pos + bytes([79]) * (W - 64 - pos) + BORDER
    return (
        BLANK * 16
        + code * 16
        + BLANK * 16
        + complement * 16
        + BLANK * 16
        + row * 50
        + BLANK * 14
        + ruler * 12
        + BLANK * 24
        + BACKGROUND
    )


def reference(n, channel):
    return random.Random(2 * n + channel).randbytes(BURST_LENGTH)


def marker(n):
    values = array("h")
    for left, right in zip(reference(n, 0), reference(n, 1)):
        values.extend(((left - 128) * 48, (right - 128) * 48) * 2)
    if sys.byteorder != "little":
        values.byteswap()
    silence = bytes(OFFSET * 4)
    return silence + values.tobytes() + silence


def audio_match(chunk, n):
    actual = array("h", chunk[OFFSET * 4 : (OFFSET + 2 * BURST_LENGTH) * 4])
    if sys.byteorder != "little":
        actual.byteswap()
    result = []
    for channel in (0, 1):
        expected = [k - 128 for k in reference(n, channel)]
        # Match both samples of each pulse after AAC compression.
        observed = [(actual[i] + actual[i + 2]) for i in range(channel, len(actual), 4)]
        scale = math.sqrt(sum(k * k for k in observed) * sum(k * k for k in expected))
        score = sum(a * b for a, b in zip(observed, expected)) / scale if scale else 0.0
        result.append(score)
    return result


def decode_stamps(path, first, count, binary=False):
    stripes = media.ffmpeg(
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-i",
        Path(path).resolve(),
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        "crop=256:48:32:16,scale=16:3:flags=area,format=gray",
        "-fps_mode",
        "passthrough",
        "-threads",
        "1",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "-",
    )
    require(len(stripes) == count * 48, "解码条纹数不符。")
    for i in range(count):
        band = stripes[48 * i : 48 * (i + 1)]
        code = sum((v > 127) << b for b, v in enumerate(band[:16]))
        complement = sum((v > 127) << b for b, v in enumerate(band[32:]))
        require(code ^ complement == 65535, "画面条纹和反码不匹配。")
        if not binary:
            for shift in (8, 4, 2, 1):
                code ^= code >> shift
        require(
            code == first + i,
            f"位置 {first + i} 读到画面 {code}。",
        )
    return count


def verify_audio(path, count, folder):
    # Read one picture's worth of samples at a time. Never load the entire soundtrack.
    scores = [1.0, 1.0]
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-protocol_whitelist",
        media.PROTOCOLS,
        "-i",
        path,
        "-map",
        "0:a:0",
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(RATE),
        "-ac",
        "2",
        "-f",
        "s16le",
        "-",
    ]
    with (folder / "audio-log.txt").open("wb") as log:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log) as p:
            try:
                for n in range(count):
                    raw = p.stdout.read(media.SAMPLES * 4)
                    require(len(raw) == media.SAMPLES * 4, f"第 {n} 帧声音缺失。")
                    matches = audio_match(raw, n)
                    for k, score in enumerate(matches):
                        scores[k] = min(scores[k], score)
                        require(score >= 0.65, f"声音标记不符 {n} 声道 {k + 1}，相关度 {score:.3f}。")
                extra = len(p.stdout.read())
                require(extra <= 1024 * 4 and p.wait(timeout=90) == 0, "解码末尾存在异常采样。")
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=15)
    return {
        "blocks_per_channel": count,
        "matched_stereo_blocks": count * 2,
        "min_correlation": [round(s, 5) for s in scores],
        "threshold": 0.65,
        "trailing_decoder_samples": extra // 4,
    }


class StampRenderer:
    kind = "demo"
    size = SIZE

    def __init__(self, plan, binary=False):
        self.binary = binary
        self.lengths = {s["id"]: s["frames"] for s in plan["shots"]}
        self.checked = Counter()
        self.used = 0

    def identity(self, shot, index):
        return {"offline_sync_pattern": 1, "first_frame": shot["start"]}

    def source(self, shot, index, previous, work):
        lead, raw = shot["trim_in"], shot["raw_frames"]
        first = shot["start"] - lead
        if shot["join"] == "motion":
            tail, audio = tail_pair(previous, self.lengths[shot["parent"]], lead, SIZE, work)
            self.checked["motion_frames"] += decode_stamps(tail, first, lead, self.binary)
            with wave.open(str(audio), "rb") as stream:
                for n in range(first, first + lead):
                    values = audio_match(stream.readframes(media.SAMPLES), n)
                    require(min(values) > 0.999, "运动接续声音截取不符。")
                    self.checked["guide_audio_blocks"] += 1
        elif shot["join"] == "continue":
            frame = work / "last.png"
            media.tail_frame(previous, self.lengths[shot["parent"]], frame)
            self.checked["single_frames"] += decode_stamps(frame, first, 1, self.binary)
        else:
            require(previous is None, "独立切镜不应引用前一段。")
        y, pcm = work / "timeline.yuv", work / "markers.wav"
        with y.open("xb") as images, wave.open(str(pcm), "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(RATE)
            audio.setnframes(media.SAMPLES * raw)
            for n in range(first, first + raw):
                # A leading trim on a fresh shot protects its last frame for
                # the next guide. Poison padding so an off-by-one cannot pass.
                pad = (shot["join"] == "cut" and n < shot["start"]) or n >= shot["start"] + shot["frames"]
                stamp = 60000 + n - first if pad else n
                images.write(picture(stamp, self.binary))
                audio.writeframesraw(marker(stamp))
        target = work / "fixture.mov"
        media.ffmpeg(
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-s",
            f"{W}x{H}",
            "-r",
            str(FPS),
            "-i",
            y,
            "-i",
            pcm,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-qp",
            "0",
            "-threads",
            "2",
            "-c:a",
            "pcm_s16le",
            target,
        )
        self.used += 1
        return target


def trial(report, minutes, binary=False):
    report = report.absolute()
    require(report.suffix == ".json" and not report.exists(), "请提供新报告位置。")
    report.parent.mkdir(parents=True, exist_ok=True)
    require(shutil.disk_usage(report.parent).free > 1024**3, "临时验证请预留 1 GiB 空间。")
    started = time.monotonic()
    record = {
        "version": VERSION,
        "contacted": False,
        "model_generated": False,
        "started": now(),
        "purpose": "在本机自动生成独立帧号、反码和双声道短噪声标记。逐个核对交付画面和声音块，验证切点、运动参考与裁切。未做模型推理。",
    }
    with tempfile.TemporaryDirectory(prefix="jx-clock-", dir=report.parent) as name:
        test = Path(name)
        doc = test / "project.json"
        scenes = []
        for m in range(minutes):
            for j, (duration, join, lead) in enumerate(
                (
                    (10, "cut", 0),
                    (14, "motion", 5),
                    (12, "motion", 22),
                    (11, "motion", 39),
                    (13, "continue", 1),
                )
            ):
                item = {
                    "id": f"m{m + 1:02d}_{j + 1}",
                    "seconds": duration,
                    "prompt": "本机时间标记校准",
                    "join": join,
                }
                if join == "motion":
                    item["guide_frames"] = lead
                scenes.append(item)
        write(
            doc,
            {
                "schema": 3,
                "project": "sync_trial",
                "title": "音画帧号与接续标定",
                "seconds": minutes * 60,
                "scenes": scenes,
            },
        )
        plan = get_plan(doc)
        shots = plan["shots"]
        require(len(shots) == 5 * minutes, "校准段数错误。")
        require([s["trim_in"] for s in shots] == [3, 5, 22, 39, 1] * minutes, "接续方案发生变化。")
        source = StampRenderer(plan, binary)

        def progress(row):
            if row["status"] == "recorded" and row["new"] % 5 == 0:
                print(f"Verified and staged {row['new']} / {row['total']} segments.", flush=True)

        state = produce(plan, project_dir(doc, plan), source, notify=progress)
        require(state["status"] == "complete" and source.used == len(shots), "实际输出片段不足。")
        out = Path(state["output"])
        expected = plan["frames"]
        print("Reading frame identities and stereo markers.", flush=True)
        record.update(
            joined_frames=expected,
            clips=source.used,
            raw_frames=sum(s["raw_frames"] for s in shots),
            joins=dict(Counter(s["join"] for s in shots[1:])),
            removed_head_frames=sum(s["trim_in"] for s in shots),
            removed_tail_frames=sum(s["trim_out"] for s in shots),
            guides=dict(source.checked),
            duration=minutes * 60,
            frame_size=list(SIZE),
            fps=FPS,
            sample_rate=RATE,
            stamp_format="binary" if binary else "gray",
            video_stamps=decode_stamps(out, 0, expected, binary),
            audio_stamps=verify_audio(out, expected, test),
            video_sha256=file_digest(out),
            output_bytes=out.stat().st_size,
        )
        require(
            record["raw_frames"] - record["removed_head_frames"] - record["removed_tail_frames"]
            == expected,
            "收尾帧数与原始片段不匹配。",
        )
        result = inspect_cut(doc, plan, kind="demo")
        info = read(result["report"])
        require(not any(t["off_grid"] for t in info["clock"].values()), "出现时间基偏差。")
        jumps = [a for a in info["alerts"] if a["type"] == "picture_jump"]
        # Ordinary binary can flip many bars at once, unlike Gray code.
        # Identify these from the independently known frame indices.
        for event in jumps:
            n = event["peak_frame"]
            changes = (n ^ (n - 1)).bit_count()
            require(binary and changes >= 12 and n == event["cut_frame"], f"意外画面跳变 {event!r}")
            event["binary_digits_changed"] = changes
        record["picture_warnings"] = jumps
        if binary:
            record["calibration_note"] = (
                "普通二进制计数器进位时，条纹会同时翻转。保留技术提示，用独立的格雷码测试复核。"
            )
        record.update(
            clock=info["clock"],
            alerts=dict(Counter(a["type"] for a in info["alerts"])),
            cut_count=len(info["cuts"]),
            first_frame=0,
            last_frame=expected - 1,
        )
    record.update(
        finished=now(),
        test_files_removed=True,
        status="passed",
        elapsed_s=round(time.monotonic() - started, 2),
    )
    write(report, record)
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="带独立音画标记的离线接续验证。")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--minutes", type=int, default=1, choices=range(1, 31))
    parser.add_argument(
        "--binary", action="store_true", help="使用可能同时翻转多个条纹的二进制帧号，对照默认的格雷码。"
    )
    args = parser.parse_args()
    trial(args.report, args.minutes, args.binary)
