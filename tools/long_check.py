"""Repeat a known one-minute fixture for a 30-minute local edit stress test.

The report is kept. A temporary directory owns the full-length test movies.
No material from a model, network, media search or account is required.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))
from jx import FPS, VERSION, media
from jx.files import file_digest, read, require, now, write
from jx.finishing import finish
from jx.plan import get_plan
from jx.quality import inspect_cut

DURATIONS = (10, 14, 12, 11, 13)
CYCLES = 30
SIZE = (640, 360)


def trial(source, out):
    source = source.resolve()
    out = out.absolute()
    require(out.suffix == ".json" and not out.exists(), "请提供一个新的 JSON 报告文件名。")
    out.parent.mkdir(parents=True, exist_ok=True)
    require(shutil.disk_usage(out.parent).free > 2 * 1024**3, "该项开发压力测试需要至少 2 GiB 可用空间。")
    start = time.monotonic()
    facts = media.verify(source, 60 * FPS, decode=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix="long-trial-") as dirname:
        temp = Path(dirname)
        doc = temp / "project.json"
        histories = []
        inputs = []
        scheduled = []
        cur = 0
        for i, seconds in enumerate(DURATIONS):
            part = temp / f"shot{i}.mov"
            media.normalize(source, part, seconds * FPS, SIZE, start=cur * FPS)
            inputs.append(part)
            cur += seconds
        print("Five accepted A/V extracts prepared.", flush=True)
        for run in range(CYCLES):
            for i, seconds in enumerate(DURATIONS):
                histories.append(
                    {
                        "id": f"cycle{run + 1:02d}_{i + 1}",
                        "seconds": seconds,
                        "prompt": "本地运动画面和环境声的重复编排试验",
                        "cues": [
                            {
                                "start": 0.25,
                                "end": seconds * 0.5,
                                "text": f"第 {run + 1:02d} 轮 · 第 {i + 1} 镜",
                            },
                            {"start": seconds * 0.5, "end": seconds - 0.25, "text": f"本镜 {seconds} 秒"},
                        ],
                    }
                )
                scheduled.append(inputs[i])
        write(
            doc,
            {
                "schema": 3,
                "project": "long_trial",
                "title": "动态三十分钟离线验收",
                "seconds": 1800,
                "scenes": histories,
            },
        )
        plan = get_plan(doc)
        require(len(plan["shots"]) == 150, "测试输入镜头数不正确。")
        lengths = [s["frames"] for s in plan["shots"]]
        film = temp / "raw" / "timeline.mp4"
        combined = media.assemble(scheduled, lengths, film, SIZE, ["alac"] * len(scheduled))
        staged = len(list(film.parent.glob("take*.mov")))
        print("Assembled", combined["frames"], "frames using", staged, "staged files.", flush=True)
        require(staged == 5, "重复剪辑产生了多余的临时素材。")
        finished = finish(doc, plan, video=film)
        require(finished["subtitle_count"] == 300, "时长压力测试字幕数量异常。")
        subtitles = (
            media.ffmpeg(
                "-protocol_whitelist",
                media.PROTOCOLS,
                "-i",
                finished["output"],
                "-map",
                "0:s:0",
                "-f",
                "srt",
                "-",
            )
            .decode("utf8")
            .replace("\r", "")
        )
        require(
            subtitles.strip() == media.subtitles(plan["subtitles"]).decode("utf8").strip(),
            "内嵌字幕时间和文本不一致。",
        )
        print("Mastered and recovered all 300 subtitles.", flush=True)
        result = inspect_cut(doc, plan, kind="finish")
        report = read(result["report"])
        require(all(x["off_grid"] == 0 for x in report["clock"].values()), "出现异常时间戳。")
        require(
            len(report["cuts"]) == 149 and report["clock"]["picture"]["units"] == 43200,
            "切点或帧数异常。",
        )
        require(report["clock"]["sound"]["units"] == 86400000, "音频总采样数异常。")
        require(report["volume_db"].get("max_volume", -100) > -60, "测试成片缺少环境音。")
        actual_cuts = [
            round((item["start"] + item["end"]) * 0.5, 4)
            for item in report["alerts"]
            if item["type"] == "jump"
        ]
        loops = [60 * k for k in range(1, CYCLES)]
        summary = {
            "version": VERSION,
            "finished": now(),
            "contacted": False,
            "model_generated": False,
            "purpose": "一分钟本地动态样片重复编排 30 次。验证剪辑、音轨、字幕和时间戳。没有生成半小时的新剧情。",
            "source_sha256": file_digest(source),
            "source_media": facts,
            "durations": DURATIONS,
            "cycles": CYCLES,
            "segments": len(lengths),
            "unique_inputs": len(inputs),
            "staged_files": staged,
            "cuts": len(report["cuts"]),
            "thumbnail_count": 2 * len(report["cuts"]),
            "media": finished["media"],
            "frames": plan["frames"],
            "clock": report["clock"],
            "subtitle_count": finished["subtitle_count"],
            "subtitle_roundtrip": True,
            "levels_db": report["volume_db"],
            "alerts": dict(Counter(item["type"] for item in report["alerts"])),
            "jump_seconds": actual_cuts,
            "only_cycle_joins": bool(actual_cuts) and set(actual_cuts) <= set(loops),
            "non_loop_alerts": [
                item
                for item in report["alerts"]
                if item["type"] != "jump" or round((item["start"] + item["end"]) * 0.5, 4) not in loops
            ],
            "output_sha256": finished["sha256"],
            "output_bytes": Path(finished["output"]).stat().st_size,
            "temporary_bytes_at_finish": sum(x.stat().st_size for x in temp.rglob("*") if x.is_file()),
            "elapsed_seconds": round(time.monotonic() - start, 2),
            "status": "passed",
        }
    write(out, summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="开发用 30 分钟剪辑压力测试，工作文件完成后移除。")
    ap.add_argument("source", type=Path, help="60 秒测试视频")
    ap.add_argument("report", type=Path, help="新的 JSON 报告路径")
    ns = ap.parse_args()
    trial(ns.source, ns.report)
