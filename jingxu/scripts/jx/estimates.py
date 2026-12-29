"""Cost scenarios, observed pacing and explicit per-session estimates. No scheduler or network."""

from __future__ import annotations

import csv
import io
import math

from . import FPS
from .files import atomic_bytes, fingerprint, integer, number, read, require, under, write
from .plan import estimate

BUFFER = 90


def observed_reserve(rows, shot, canvas):
    """Heuristic to avoid starting another same-mode shot close to a session boundary."""
    key = profile(shot, canvas)
    recent = [r["seconds"] / r["raw_frames"] for r in rows if r.get("profile") == key][-4:]
    if not recent:
        return None
    # An upper recent per-frame observation plus a margin for variability and saving.
    return math.ceil(1.15 * max(recent) * shot["raw_frames"] + 45.0)


def profile(shot, canvas):
    family = "reference" if shot["mode"] == "reference" else "base"
    steps = "fast" if shot.get("turbo") else "regular"
    window = "windowed" if shot.get("windowed") and shot["raw_frames"] > 124 else "full"
    return f"{family}/{canvas[0]}x{canvas[1]}/{steps}/{window}"


def calibrate(path, plan):
    """Accept only a local report with explicit measured, model-side timing rows."""
    data = read(path)
    require(isinstance(data, dict), "测速回执格式不符。", "invalid_profile")
    report = data.get("report", data)
    require(
        isinstance(report, dict)
        and report.get("kind") == "h3"
        and report.get("status") in ("paused", "complete")
        and isinstance(report.get("hardware"), dict)
        and "A100" in str(report["hardware"].get("gpu", ""))
        and not report.get("simulated"),
        "需要标明 A100 机器和实际渲染记录的 H3 回执。",
        "invalid_profile",
    )
    measures = report.get("measurements")
    require(
        isinstance(measures, list) and 0 < len(measures) <= 450,
        "回执中没有同批新生成镜头的有效测速记录。",
        "invalid_profile",
    )
    applicable = {profile(s, plan["canvas"]) for s in plan["shots"] if s["mode"] != "clip"}
    groups = {}
    for item in measures:
        require(
            isinstance(item, dict) and isinstance(item.get("profile"), str),
            "测速字段不符。",
            "invalid_profile",
        )
        tag = item["profile"]
        if tag not in applicable:
            continue
        elapsed = number(item.get("seconds"), 0.001, 86400, "实际镜头秒数")
        frames = integer(item.get("raw_frames"), 124, 362, "实际生成帧数")
        row = groups.setdefault(tag, {"shots": 0, "seconds": 0.0, "raw_frames": 0})
        row["shots"] += 1
        row["raw_frames"] += frames
        row["seconds"] += elapsed
    require(groups, "回执没有与本次画幅、模式和加速设置相符的样本。", "invalid_profile")
    return {
        key: {
            "samples": item["shots"],
            "seconds_per_10s": round(item["seconds"] * 10 * FPS / item["raw_frames"], 3),
        }
        for key, item in sorted(groups.items())
    }


def forecast(
    plan,
    *,
    unit_rate=6.73,
    sec_per_10=370,
    attempts=1.0,
    setup_minutes=6,
    minutes=90,
    max_cu=None,
    limit=None,
    profiles=None,
):
    """Greedy, chronological packing. No shot is ever split across two billed sessions."""
    simple = estimate(plan, unit_rate, sec_per_10, attempts, setup_minutes)
    minutes = integer(minutes, 3, 1440, "每批分钟")
    if max_cu is not None:
        max_cu = number(max_cu, 0.1, 10000, "每批 CU 上限")
    if limit is not None:
        limit = integer(limit, 1, 450, "每批段数")
    profiles = profiles or {}
    assumptions = {
        "rate": unit_rate,
        "fallback_sec_per_ten": sec_per_10,
        "attempts": attempts,
        "setup_minutes_per_batch": setup_minutes,
        "reserve_seconds_per_batch": BUFFER,
        "minutes": minutes,
        "max_cu": max_cu,
        "limit": limit,
        "profiles": profiles,
    }
    result = {
        "revision": plan["revision"],
        "assumptions": assumptions,
        "batches": [],
        "status": "scenario",
        "automatic_launch": False,
        "basis": "按整镜顺序排批，假定每批都重新准备环境。模型时间随设置和机器变化，输出与回传耗时未实测。仅作估算。",
    }
    if plan.get("sources") or all(s["mode"] == "clip" for s in plan["shots"]):
        result.update(
            status="local_only",
            batch_count=0,
            estimate_hours=0.0,
            estimate_cu=0.0,
            basis="本地已有视频剪辑不使用 H3 计算单元。",
        )
        return result
    shot_seconds = []
    uses = 0
    for shot in plan["shots"]:
        tag = profile(shot, plan["canvas"])
        speed = profiles.get(tag, {}).get("seconds_per_10s", sec_per_10)
        if tag in profiles:
            uses += 1
        shot_seconds.append(shot["raw_frames"] * speed * attempts / (10 * FPS))
    ceiling = minutes * 60
    if max_cu is not None:
        ceiling = min(ceiling, max_cu * 0.95 * 3600 / unit_rate)
    usable = ceiling - setup_minutes * 60 - BUFFER
    result.update(
        usable_render_minutes=round(max(0, usable / 60), 3),
        calibrated_shots=uses,
        raw_seconds=simple["raw_seconds"],
        unbatched_cu=round((sum(shot_seconds) / 3600 + setup_minutes / 60) * unit_rate, 3),
    )
    too_long = [plan["shots"][i]["id"] for i, sec in enumerate(shot_seconds) if sec > usable + 1e-9]
    if too_long:
        required = max(shot_seconds) + setup_minutes * 60 + BUFFER
        result.update(
            status="insufficient_scenario",
            batch_count=None,
            blocked=too_long,
            minimum_minutes=math.ceil(required / 60),
            minimum_cu=math.ceil(required * unit_rate / 36 / 0.95) / 100,
            basis="按当前假设，至少一段无法放进单批预算。先缩短试片或用真实测速更新假设。工具不会自行增加预算。",
        )
        return result
    first = 0
    work_s = 0.0

    def append(stop):
        segment = plan["shots"][first:stop]
        work = setup_minutes * 60 + work_s
        result["batches"].append(
            {
                "batch": len(result["batches"]) + 1,
                "start": segment[0]["id"],
                "end": segment[-1]["id"],
                "count": len(segment),
                "render_minutes": round(work_s / 60, 3),
                "duration_seconds": round(sum(s["frames"] for s in segment) / FPS, 4),
                "minutes_including_setup": round(work / 60, 3),
                "cu": round(work * unit_rate / 3600, 3),
            }
        )

    for i, work in enumerate(shot_seconds):
        if work_s and (work_s + work > usable + 1e-9 or (limit and i - first >= limit)):
            append(i)
            first = i
            work_s = 0.0
        work_s += work
    append(len(shot_seconds))
    count = len(result["batches"])
    total = sum(shot_seconds) + count * setup_minutes * 60
    result.update(
        batch_count=count,
        estimate_hours=round(total / 3600, 3),
        estimate_cu=round(total * unit_rate / 3600, 3),
        setup_hours=round(count * setup_minutes / 60, 3),
        cu_including_reserve=round((total + count * BUFFER) * unit_rate / 3600, 3),
    )
    return result


def summary(result):
    brief = {k: v for k, v in result.items() if k not in ("batches", "blocked")}
    if result.get("blocked"):
        brief["first_blocked"] = result["blocked"][0]
        brief["blocked_count"] = len(result["blocked"])
    if result["batches"]:
        brief["first_batch"] = result["batches"][0]
    return brief


def save_forecast(base, result):
    key = fingerprint(result)[:16]
    stem = f"forecasts/{result['revision']}-{key}"
    file = under(base, stem + ".json")
    write(file, result)
    saved = {"forecast_file": str(file)}
    if result["batches"]:
        buffer = io.StringIO(newline="")
        table = csv.writer(buffer)
        table.writerow(
            ["批次", "首段", "末段", "段数", "交付秒数", "渲染估计分钟", "含准备时间的分钟", "估计 CU"]
        )
        for row in result["batches"]:
            table.writerow(
                [
                    row[k]
                    for k in (
                        "batch",
                        "start",
                        "end",
                        "count",
                        "duration_seconds",
                        "render_minutes",
                        "minutes_including_setup",
                        "cu",
                    )
                ]
            )
        sheet = under(base, stem + ".csv")
        atomic_bytes(sheet, buffer.getvalue().encode("utf-8-sig"))
        saved["batch_csv"] = str(sheet)
    return saved
