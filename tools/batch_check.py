"""Twenty-two independent offline CLI invocations against one 30-minute planning example."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "jingxu" / "scripts" / "jingxu.py"
sys.path.insert(0, str(CLI.parent))
from jx import VERSION
from jx.files import file_digest, read, require, now, write
from jx.plan import get_plan


def launch(*args):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", CLI, *map(str, args)],
        timeout=600,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONUTF8": "1", "JINGXU_OFFLINE": "1", "JINGXU_NO_BROWSER": "1"},
    )
    require(result.returncode == 0, f"离线命令失败 {args[0]} {result.stderr[-960:]}")
    return json.loads(result.stdout)


def trial(directory, report):
    directory.mkdir(exist_ok=True, parents=True)
    require(shutil.disk_usage(directory).free > 1024**3, "测试需要 1 GiB 可用空间。")
    require(report.suffix == ".json" and not report.exists(), "请填写新的验收报告文件名。")
    start = time.monotonic()
    runs = []
    data = {
        "version": VERSION,
        "started": now(),
        "contacted": False,
        "model_generated": False,
        "purpose": "使用半小时《沿岸一日》制作单，分批调用相互独立的命令行进程。仅生成离线静音计时卡，未进行实际计费或模型推理。",
    }
    with tempfile.TemporaryDirectory(dir=directory, prefix="jx-series-") as workspace:
        sheet = Path(launch("init", Path(workspace) / "film", "--template", "coast30")["created"])
        plan = get_plan(sheet)
        scenario = launch("plan", sheet, "--max-cu", "8", "--batches", "--save", "--short")["forecast"]
        batches = scenario["batches"]
        require(len(batches) == 22 and len(plan["shots"]) == 150, "默认批次规划有变化，请重新核对。")
        data.update(
            revision=plan["revision"],
            duration_s=plan["seconds"],
            planned_batches=len(batches),
            nominal_max_cu=8,
            estimated_cu=scenario["estimate_cu"],
        )
        previous = 0
        for row in batches:
            n = row["batch"]
            began = time.monotonic()
            result = launch("rehearse", sheet, "--limit", row["count"])
            require(
                result["status"] == ("complete" if n == len(batches) else "paused"),
                f"第 {n} 批状态异常。",
            )
            require(
                result["new"] == row["count"] and result["reused"] == previous, "续做未使用预期片段。"
            )
            previous += row["count"]
            require(result["completed"][-1]["id"] == row["end"], "批次边界有误。")
            verified = launch("status", sheet, "--kind", "rehearsal")
            require(
                verified["run"] == result["run"] and not verified.get("local_files_missing"),
                "本地进度回读不符。",
            )
            info = read(result["evidence"])
            require(
                info["weights_downloaded"] == 0 and not info["contacted"] and not info["model_generated"],
                "离线任务越界。",
            )
            require(len(info["tested"]) == previous, "演练证据有缺漏。")
            view = result["screening"]
            require(view["ready"] == previous and view["frames"] == previous * 288, "预览时长不符。")
            require(file_digest(view["video"]) == view["sha256"], "预览内容和回执不一致。")
            recorded = {
                "batch": n,
                "new": result["new"],
                "reused": result["reused"],
                "first": row["start"],
                "last": row["end"],
                "preview_frames": view["frames"],
                "preview_s": view["frames"] / 24,
                "status": result["status"],
                "elapsed_s": round(time.monotonic() - began, 2),
            }
            runs.append(recorded)
            print(json.dumps(recorded, ensure_ascii=True), flush=True)
        data.update(
            batches=runs,
            output_sha256=result["sha256"],
            media=launch("verify", result["output"], "--frames", 43200),
        )
        repeated = launch("rehearse", sheet, "--limit", "1")
        require(
            repeated["new"] == 0 and repeated["reused"] == 150 and repeated["sha256"] == result["sha256"],
            "完整复用时没有恢复对应成片。",
        )
        data["repeat"] = {"new": repeated["new"], "reused": repeated["reused"], "same_sha256": True}
        changed = launch(
            "revise",
            sheet,
            "--shot",
            "noon_beach-003",
            "--prompt",
            "退潮后露出一条细长的水痕。",
            "--write",
        )
        require(not changed["review_dependent"] and len(changed["preserved"]) == 149, "返修范围不符。")
        revised = launch("rehearse", changed["manifest"], "--limit", "1")
        require(
            revised["status"] == "complete" and revised["new"] == 1 and revised["reused"] == 149,
            "独立单段返修错误。",
        )
        old = launch("status", sheet, "--kind", "rehearsal")
        require(
            old["revision"] == plan["revision"] and old["sha256"] == result["sha256"],
            "早期影片回执被替换。",
        )
        data["retake"] = {
            "shot": "noon_beach-003",
            "new": revised["new"],
            "reused": revised["reused"],
            "prior_preserved": True,
            "revision": revised["revision"],
        }
        data["scratch_mib"] = launch("storage", sheet)["unique_mib"]
    data.update(
        status="passed",
        finished=now(),
        elapsed_s=round(time.monotonic() - start, 2),
        test_files_removed=True,
    )
    write(report, data)
    print("PASS", len(runs), "batches,", data["elapsed_s"], "seconds", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="反复启动 22 个离线制片进程进行分批验收，需 FFmpeg 和 1 GiB 临时空间。"
    )
    ap.add_argument("--directory", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ns = ap.parse_args()
    trial(ns.directory.resolve(), ns.report.resolve())
