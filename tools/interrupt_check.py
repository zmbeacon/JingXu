"""Offline exercise with a user-selected one-minute test fixture, always in a scratch project.

Only our own child exits early, at a known receipt boundary with no active encoder.
The input movie is checked before and after and is never opened for writing.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "jingxu" / "scripts" / "jingxu.py"
sys.path.insert(0, str(CLI.parent))
from jx import VERSION, media
from jx.files import file_digest, require, write, now

INTERRUPT = """
from pathlib import Path
import sys, os
sys.path.insert(0,sys.argv[1])
from jx.plan import project_dir,get_plan
from jx.production import Clips,produce
doc=Path(sys.argv[2])
spec=get_plan(doc)
def event(row):
    if row["status"]==sys.argv[3] and (row["status"]=="assembling" or row["new"]==2):
        os._exit(74)
produce(spec,project_dir(doc,spec),Clips(spec,base=doc.parent),notify=event)
"""


def run(args, code=0):
    p = subprocess.run(
        [sys.executable, "-B", *args],
        timeout=300,
        capture_output=True,
        encoding="utf8",
        env={**os.environ, "PYTHONUTF8": "1"},
        stdin=subprocess.DEVNULL,
    )
    require(p.returncode == code, f"子进程结果不符 {p.returncode} {p.stderr[-480:]}")
    if code == 74:
        return
    return json.loads(p.stderr if code else p.stdout)


def interrupt(sheet, phase):
    run(["-c", INTERRUPT, CLI.parent, sheet, phase], 74)
    status = run([CLI, "status", sheet, "--kind", "import"])
    require(status["status"] == "interrupted" and status["last_phase"] == phase, "未能发现本机意外中断。")
    reject = run([CLI, "pause", sheet, "--kind", "import"], 2)
    require(reject["error"] == "not_active", "已退出的进程不应接受暂停请求。")
    return {k: status[k] for k in ("status", "revision", "last_phase", "new", "reused")}


def edit(sheet, expect):
    data = run([CLI, "edit", sheet])
    require((data["new"], data["reused"]) == expect, "片段复用数量不符。")
    require(data["status"] == "complete" and data["media"]["frames"] == 1440, "交付帧数不符。")
    require(file_digest(data["output"]) == data["sha256"], "成片摘要不符。")
    return data


def trial(source, report):
    report = report.absolute()
    require(report.suffix == ".json" and not report.exists(), "请使用新的报告文件。")
    report.parent.mkdir(parents=True, exist_ok=True)
    source = source.resolve()
    require(
        shutil.disk_usage(report.parent).free > 1024**3 + source.stat().st_size, "临时测试需预留 1 GiB。"
    )
    evidence = {
        "started": now(),
        "version": VERSION,
        "contacted": False,
        "model_generated": False,
        "scenario": "在本地一分钟动态测试片上两次中断独立剪辑子进程。每次重启后检查已落盘片段和旧版影片。",
    }
    evidence["source_sha256"] = file_digest(source)
    media.verify(source, 1440, decode=True)
    with tempfile.TemporaryDirectory(prefix="jx-restart 试验 # ", dir=report.parent) as td:
        root = Path(td)
        sheet = root / "project.json"
        clip = root / "fixture.mp4"
        shutil.copyfile(source, clip)
        base = root / ".jingxu" / "lostpower" / "import"
        start = 0
        scenes = []
        for n, duration in enumerate((10, 14, 12, 11, 13), 1):
            scenes.append(
                {
                    "id": f"m{n}",
                    "seconds": duration,
                    "source": clip.name,
                    "prompt": f"本地测试片第 {n} 段",
                    "source_in": start,
                }
            )
            start += duration
        write(
            sheet,
            {
                "schema": 3,
                "project": "lostpower",
                "title": "断点试验",
                "seconds": 60,
                "quality": "draft",
                "aspect": "landscape",
                "scenes": scenes,
            },
        )
        prior = file_digest(sheet)
        evidence["first_cutoff"] = interrupt(sheet, "rendering")
        saved = {p: file_digest(p) for p in (base / "shots").rglob("*.mov")}
        require(len(saved) == 2, "断点应有两份已确认的中间文件。")
        old = edit(sheet, (3, 2))
        require(all(file_digest(p) == d for p, d in saved.items()), "已落盘片段发生变化。")
        evidence["first_recovery"] = {k: old[k] for k in ("new", "reused", "sha256", "revision", "media")}
        print("first recovery verified", flush=True)
        swap = run(
            [
                CLI,
                "recut",
                sheet,
                "--shot",
                "m3-001",
                "--source",
                clip.name,
                "--source-in",
                "1",
                "--write",
            ]
        )
        changed = Path(swap["manifest"])
        evidence["second_cutoff"] = interrupt(changed, "assembling")
        require(file_digest(old["output"]) == old["sha256"], "原成片发生变化。")
        changed_cut = edit(changed, (0, 5))
        require(changed_cut["sha256"] != old["sha256"], "换片后画面没有改变，请用有运动的测试视频。")
        evidence["second_recovery"] = {
            k: changed_cut[k] for k in ("new", "reused", "sha256", "revision", "media")
        }
        print("second recovery verified", flush=True)
        normal = edit(sheet, (0, 5))
        require(normal["sha256"] == old["sha256"] and file_digest(sheet) == prior, "没有找回原剪辑。")
        # Only damage the private, temporary intermediate, never a user file.
        bad = base / normal["completed"][1]["file"]
        require(bad.resolve().is_relative_to((base / "shots").resolve()), "临时路径越界。")
        with bad.open("r+b") as fh:
            fh.seek(201)
            byte = fh.read(1)
            fh.seek(201)
            fh.write(bytes([byte[0] ^ 1]))
        bad_sha = file_digest(bad)
        repaired = edit(sheet, (1, 4))
        require(file_digest(bad) == bad_sha, "未保留损坏副本。")
        require(repaired["sha256"] == old["sha256"], "本次修复未还原原成片。")
        require(file_digest(changed_cut["output"]) == changed_cut["sha256"], "换片成片发生变化。")
        evidence["repair"] = {
            "new": 1,
            "reused": 4,
            "damaged_copy_preserved": True,
            "old_output_preserved": True,
            "alternate_output_preserved": True,
        }
        evidence["restored_without_regeneration"] = True
        print("version recovery and damaged file isolation verified", flush=True)
    require(file_digest(source) == evidence["source_sha256"], "输入影片已改变。")
    evidence.update(status="passed", finished=now(), source_unchanged=True, test_files_removed=True)
    write(report, evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在临时项目测试两次意外中断，仅使用 60 秒动态样片。")
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    trial(args.source, args.report)
