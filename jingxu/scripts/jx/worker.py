"""GPU-side code. Entrypoint runs only from a locally authorized job archive."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import zipfile
from contextlib import ExitStack
from pathlib import Path

from . import VERSION
from .chunks import proof
from .estimates import observed_reserve
from .comfy import Engine, H3
from .files import Error, atomic_bytes, read, require, under, write, now
from .graph import MODEL_REV, files_for
from .plan import compile_plan
from .production import produce
from .runtime import inspect_vm, prepare_weights, setup


def unpack_job(archive, base):
    """Extract only declared, digest-addressed reference files. Never unpack arbitrary entries."""
    with zipfile.ZipFile(archive) as bundle:
        cfg = json.loads(bundle.read("input/settings.json"))
        data = json.loads(bundle.read("input/project.json"))
        files = cfg["files"]
        for name, ref in files.items():
            require(re.fullmatch("[a-f0-9]{64}", ref["sha256"]), "无效素材摘要。")
            require(
                not name.startswith((".", "/", "\\"))
                and ":" not in name
                and "\\" not in name
                and ".." not in name.split("/"),
                "无效素材路径。",
            )
            dest = under(base, name)
            require(not dest.exists(), "重复的素材路径。")
            entry = bundle.getinfo("input/blobs/" + ref["sha256"])
            require(entry.file_size == ref["bytes"] <= 20 * 1024**2, "素材长度异常。")
            atomic_bytes(dest, bundle.read(entry))
        plan = compile_plan(data, base)
        require(not plan.get("sources"), "云端不执行本地素材清单。")
        require(
            plan["files"] == files and plan["revision"] == cfg["revision"],
            "传输后的制作单或素材与本地不符。",
        )
        require(cfg["version"] == VERSION, "制作工具版本不匹配。")
        return plan, cfg


def entry():
    require(os.environ.get("JINGXU_OFFLINE") != "1", "此环境为离线模式。")
    job = os.environ.get("JINGXU_JOB", "")
    require(re.fullmatch("jx-[a-f0-9]{16}", job), "仅允许在授权的 GPU 作业内调用。")
    archive = Path(sys.argv[0]).resolve()
    content = Path("/content")
    require(
        archive == content / (job + ".pyz") and sys.platform.startswith("linux"),
        "运行环境或作业文件不符。",
    )
    return _execute(content, archive, job, int(os.environ.get("JINGXU_SECONDS", "0")))


def _execute(content, archive, job, seconds):
    """One isolated batch. The caller supplies the VM paths, never end-user strings."""
    require(re.fullmatch(r"jx-[0-9a-f]{16}", job), "作业编号不合法。")
    receipt = content / f"{job}.json"
    live_path = content / f"{job}.progress.json"
    stop_path = content / f"{job}.pause"
    until = time.monotonic() + min(86400, max(0, seconds))
    report = {"job": job, "version": VERSION, "status": "preparing"}
    persisted = False
    counts = {}
    provider = None

    def announce(event):
        if event.get("kind") == "h3":
            counts.update(
                {key: event[key] for key in ("new", "reused", "total", "current") if key in event}
            )
        write(live_path, {"job": job, "updated": now(), **event})
        print("JX_EVENT " + json.dumps(event, ensure_ascii=True), flush=True)

    try:
        announce({"phase": "preflight"})
        drive = content / "drive" / "MyDrive"
        require(
            os.path.ismount(content / "drive") and drive.is_dir(),
            "没有可验证的 Drive 挂载，禁止将临时盘当作永久存储。",
            "drive_offline",
        )
        with tempfile.TemporaryDirectory(dir=content, prefix="jx-") as tmp:
            temp = Path(tmp)
            assets = temp / "refs"
            assets.mkdir()
            plan, cfg = unpack_job(archive, assets)
            require(cfg["job"] == job, "作业编号不一致。")
            report.update(project=plan["project"], revision=plan["revision"])
            vm = inspect_vm(plan, temp, until)
            report["hardware"] = vm
            announce(vm)
            base = under(drive, Path("JingXu") / plan["project"])
            base.mkdir(parents=True, exist_ok=True)
            receipt_check = under(base, f"jobs/{job}-started.json")
            write(receipt_check, report)
            require(read(receipt_check) == report, "无法确认 Drive 写入。", "drive_write")
            persisted = True
            cache = under(drive, f"JingXu/_models/{MODEL_REV}") if cfg["cache"] else None

            def progress(event):
                require(not stop_path.exists(), "已请求停止云端准备。", "paused")
                announce(event)

            # Lazily open the GPU service only after checking the exact edit receipts.
            # A limited or resumed batch should not download other model families.
            with ExitStack() as engines:
                provider = H3(plan, assets, None)
                loaded = set()
                checkout = python = None

                def before(shot):
                    nonlocal checkout, python
                    require(not stop_path.exists(), "本次请求已暂停。", "paused")
                    available = until - time.monotonic()
                    if available <= (45 if shot else 20):
                        return False
                    if shot is None:
                        return
                    predicted = observed_reserve(provider.measurements, shot, plan["canvas"])
                    if predicted and available < predicted:
                        report["time_guard"] = {
                            "available_seconds": max(0, int(available)),
                            "estimated_need_seconds": predicted,
                            "shot": shot["id"],
                        }
                        return False
                    one = {"shots": [shot]}
                    needed = set(files_for(one))
                    if needed <= loaded and provider.engine is not None:
                        return
                    if checkout is None:
                        progress({"phase": "environment"})
                        checkout, python = setup(temp, until)
                    # Restart only when new model files appear. This refreshes
                    # ComfyUI's catalog and frees the previous family's VRAM.
                    if provider.engine is not None:
                        engines.close()
                        provider.engine = None
                    progress({"phase": "weights", "current": shot["id"]})
                    prepare_weights(one, checkout / "models", cache, until, progress, loaded=loaded)
                    loaded.update(needed)
                    progress({"phase": "starting_engine"})
                    provider.engine = engines.enter_context(Engine(checkout, python, temp, until - 20))

                state = produce(
                    plan,
                    base,
                    provider,
                    scratch=temp,
                    notify=announce,
                    limit=cfg["limit"],
                    before=before,
                    stopping=stop_path.exists,
                )
                report["prepared_models"] = sorted(loaded)
            report.update(state)
            report["drive_folder"] = str(base.relative_to(drive))
            if state["status"] == "complete":
                report["output_bytes"] = Path(state["output"]).stat().st_size
                report["blocks"] = proof(state["output"], state["sha256"])
            if state.get("screening"):
                screen = report["screening"]
                screen["blocks"] = proof(screen["video"], screen["sha256"])
                screen["data_blocks"] = proof(screen["data"], screen["data_sha256"])
            write(under(base, f"jobs/{job}.json"), report)
            require(read(under(base, f"jobs/{job}.json")) == report, "云端回执写入不完整。")
            write(receipt, report)
            announce({"status": state["status"], "job": job})
    except BaseException as exc:
        # Never return shell output, private URLs, prompt text or provider tokens through status.
        reason = getattr(exc, "code", type(exc).__name__)
        if persisted and reason in ("budget", "paused"):
            report.update(
                status="paused",
                reason=reason,
                pause_reason="user" if reason == "paused" else "budget",
                kind="h3",
                new=0,
                reused=0,
                preview_deferred=True,
                drive_folder=str(base.relative_to(drive)),
            )
            report.update(counts)
            if provider:
                report["measurements"] = list(provider.measurements)
            write(under(base, f"jobs/{job}.json"), report)
            write(receipt, report)
            announce({"status": "paused", "reason": reason})
            return 0
        report.update(status="failed", reason=reason)
        if isinstance(exc, Error):
            report["error"] = str(exc)[:320]
        write(receipt, report)
        announce({"status": "failed", "reason": report["reason"]})
        return 2
    return 0
