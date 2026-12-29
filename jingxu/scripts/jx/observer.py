"""Observe one explicitly launched GPU job. Never retry a non-idempotent submission."""

from __future__ import annotations

import math
import queue
import threading
import time
from pathlib import Path

from .files import Error, now, read, require, write
from .production import wants_pause


class Budget:
    """Account-wide estimate, bounded by both the wall clock and the CU ceiling."""

    def __init__(self, initial, max_cu, minutes, started, clock=time.monotonic):
        self.clock = clock
        self.started = self.last = started
        self.deadline = started + minutes * 60
        self.cap = 0.95 * max_cu
        self.initial = initial
        self.observed = 0.0
        self.rate = 0.0
        self.elapsed_cost = 0.0

    def sample(self, status):
        now_s = self.clock()
        rate = status["rate"]
        require(
            rate > 0 and math.isfinite(rate) and status["active"] > 0,
            "无法确认当前计费速率，暂停任务。",
            "usage_unknown",
        )
        self.elapsed_cost += max(0.0, now_s - self.last) * max(rate, self.rate) / 3600
        self.observed = max(self.observed, self.initial["balance"] - status["balance"], 0.0)
        self.last = now_s
        self.rate = rate
        cu = max(self.elapsed_cost, self.observed)
        limit = min(max(0, self.cap - cu), status["balance"])
        self.deadline = min(self.deadline, now_s + 3600 * limit / rate)
        return {
            "observed_account_cu": round(self.observed, 4),
            "upper_estimate_cu": round(cu, 4),
            "seconds_left": max(0, int(self.deadline - now_s)),
            "rate": rate,
        }

    def left(self, reserve=0):
        n = int(self.deadline - self.clock() - reserve)
        require(n > 0, "本次预算或时间已到安全边界，不再继续。", "budget")
        return n


def read_small(client, name, folder, suffix, dest, deadline, reserve=15):
    # Google CLI downloads to a path. Do not accidentally reuse a stale local record on CLI failure.
    part = Path(dest).with_name("reading-" + suffix + ".tmp")
    part.unlink(missing_ok=True)
    client("download", "-s", name, folder + suffix, part, timeout=min(50, deadline.left(reserve)))
    data = read(part)
    require(isinstance(data, dict) and data.get("job") == name, "云端回执编号有误。", "bad_receipt")
    part.replace(dest)
    return data


class Observer:
    def __init__(self, client, job, root, tmp, budget, state, parse_usage, *, interval=15):
        self.client, self.job, self.root, self.tmp = client, job, root, tmp
        self.budget, self.state, self.parse_usage = budget, state, parse_usage
        self.interval = interval
        self.remote = f"/content/{job}"
        self.pausing = False
        self.next_cost = budget.clock()

    def record(self, **fields):
        self.state.update(fields, updated=now())
        write(self.root / "latest.json", self.state)

    def request_stop(self, reason):
        if not self.pausing:
            request = self.tmp / "pause.json"
            write(request, {"job": self.job, "requested": now()})
            self.client(
                "upload",
                "-s",
                self.job,
                request,
                self.remote + ".pause",
                timeout=min(25, self.budget.left(20)),
            )
            self.pausing = True
            self.record(status="pause_requested", pause_reason=reason)

    def snapshot(self):
        item = read_small(
            self.client,
            self.job,
            self.remote,
            ".progress.json",
            self.tmp / "progress.json",
            self.budget,
            25,
        )
        # Only public non-sensitive progress fields are kept, never a CLI stdout dump.
        public = {
            k: v
            for k, v in item.items()
            if k
            in (
                "phase",
                "updated",
                "new",
                "reused",
                "total",
                "current",
                "status",
                "part",
                "bytes",
                "gpu",
                "vram_mib",
                "host_ram_gb",
                "scratch_free_gb",
                "saved_bytes",
                "cache_reused_bytes",
                "network_bytes",
                "discarded_bytes",
            )
            and type(v) in (int, str, float)
            and len(str(v)) < 200
        }
        self.record(progress=public)
        return item

    def meter(self):
        if self.budget.clock() < self.next_cost:
            return
        raw = self.client("usage", timeout=min(35, self.budget.left(25)))
        status = self.parse_usage(raw)
        metering = self.budget.sample(status)
        self.next_cost = self.budget.clock() + 60
        self.record(meter=metering)
        if self.budget.left(20) < 120:
            self.request_stop("budget")

    def run(self, snippet):
        output = queue.Queue(maxsize=1)

        # The long command is submitted once. Progress is read from separate files; an
        # interrupted CLI cannot enqueue a second copy of the same H3 work.
        def execute():
            try:
                self.client(
                    "exec",
                    "-s",
                    self.job,
                    "-f",
                    snippet,
                    "--timeout",
                    str(self.budget.left(45)),
                    timeout=self.budget.left(35),
                )
                output.put(None)
            except BaseException as exc:
                output.put(exc)

        worker = threading.Thread(target=execute, name="jingxu-submit", daemon=True)
        worker.start()
        missed = 0
        launch_finished = False
        launch_error = None
        while True:
            delay = min(self.interval, self.budget.left(35))
            if not launch_finished:
                try:
                    launch_error = output.get(timeout=delay)
                    launch_finished = True
                except queue.Empty:
                    pass
            else:
                time.sleep(delay)
            if launch_finished and launch_error is None:
                break
            if launch_error is not None and (
                not isinstance(launch_error, Error)
                or launch_error.code not in ("cloud_timeout", "cloud_cli")
            ):
                raise launch_error
            if wants_pause(self.root, self.job):
                self.request_stop("user")
            self.meter()
            try:
                event = self.snapshot()
            except (Error, OSError) as exc:
                missed += 1
                if missed >= 3:
                    raise Error(
                        "连续三次无法确认进度；已停止派发，优先回收自建实例。", "cloud_unconfirmed"
                    ) from exc
                continue
            missed = 0
            if event.get("status") in ("complete", "paused", "failed") and launch_finished:
                break
        # A small durable receipt is safe to fetch again. It is not a new render.
        for attempt in range(3):
            try:
                return read_small(
                    self.client, self.job, self.remote, ".json", self.tmp / "receipt.json", self.budget
                )
            except Error as exc:
                if attempt == 2 or exc.code not in ("cloud_cli", "cloud_timeout", "missing_file"):
                    raise
                time.sleep(min(1 + attempt, self.budget.left(16)))
