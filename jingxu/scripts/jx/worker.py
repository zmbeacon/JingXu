"""GPU-side code. Entrypoint runs only from a locally authorized job archive."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from . import VERSION
from .comfy import Engine, H3
from .files import (Error, atomic_bytes, file_digest, read, require, under, write, now)
from .graph import MODEL_REV, files_for
from .plan import compile_plan
from .production import produce
from .runtime import inspect_vm, prepare_weights, remaining, setup


def unpack_job(archive, base):
    """Extract only declared, digest-addressed reference images. Never unpack arbitrary entries."""
    with zipfile.ZipFile(archive) as bundle:
        cfg = json.loads(bundle.read("input/settings.json"))
        data = json.loads(bundle.read("input/project.json"))
        files = cfg["files"]
        for name, ref in files.items():
            require(re.fullmatch("[a-f0-9]{64}", ref["sha256"]), "无效素材摘要。")
            require(not name.startswith((".", "/", "\\")) and ":" not in name
                    and "\\" not in name and ".." not in name.split("/"), "无效素材路径。")
            dest = under(base, name)
            require(not dest.exists(), "重复的素材路径。")
            entry = bundle.getinfo("input/blobs/" + ref["sha256"])
            require(entry.file_size == ref["bytes"] <= 20*1024**2, "素材长度异常。")
            atomic_bytes(dest, bundle.read(entry))
        plan = compile_plan(data, base)
        require(not plan.get("sources"), "云端不执行本地素材清单。")
        require(plan["files"] == files and plan["revision"] == cfg["revision"], "传输后的制作单或素材与本地不符。")
        require(cfg["version"] == VERSION, "制作工具版本不匹配。")
        return plan, cfg


def entry():
    require(os.environ.get("JINGXU_OFFLINE") != "1", "此环境为离线模式。")
    job = os.environ.get("JINGXU_JOB", "")
    require(re.fullmatch("jx-[a-f0-9]{16}", job), "仅允许在授权的 GPU 作业内调用。")
    archive = Path(sys.argv[0]).resolve()
    content = Path("/content")
    require(archive == content / (job + ".pyz") and sys.platform.startswith("linux"),
            "运行环境或作业文件不符。")
    return _execute(content, archive, job, int(os.environ.get("JINGXU_SECONDS", 0)))


def _execute(content, archive, job, seconds):
    """One isolated batch. The caller supplies the VM paths, never end-user strings."""
    require(re.fullmatch(r"jx-[0-9a-f]{16}",job), "作业编号不合法。")
    receipt = content / f"{job}.json"
    live_path = content / f"{job}.progress.json"
    stop_path = content / f"{job}.pause"
    until = time.monotonic() + min(86400, max(0, seconds))
    report = {"job": job, "version": VERSION, "status": "preparing"}

    def announce(event):
        write(live_path, {"job": job, "updated": now(), **event})
        print("JX_EVENT " + json.dumps(event, ensure_ascii=True), flush=True)

    try:
        announce({"phase":"preflight"})
        drive = content / "drive" / "MyDrive"
        require(os.path.ismount(content / "drive") and drive.is_dir(),
                "没有可验证的 Drive 挂载，禁止将临时盘当作永久存储。", "drive_offline")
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
            announce({"phase":"environment"})
            require(not stop_path.exists(), "已取消云端准备。", "paused")
            checkout, python = setup(temp, until)
            cache = under(drive, f"JingXu/_models/{MODEL_REV}") if cfg["cache"] else None
            def progress(event):
                require(not stop_path.exists(), "已取消模型准备。", "paused")
                announce(event)

            prepare_weights(plan, checkout / "models", cache, until, progress)
            require(not stop_path.exists(), "已取消生成。", "paused")
            announce({"phase":"starting_engine"})

            def before(shot):
                remaining(until, 45 if shot else 20)

            with Engine(checkout, python, temp, until - 20) as engine:
                provider = H3(plan, assets, engine)
                state = produce(plan, base, provider, scratch=temp, notify=announce,
                                limit=cfg["limit"], before=before,
                                stopping=stop_path.exists)
            report.update(state)
            report["drive_folder"] = str(base.relative_to(drive))
            if state["status"] == "complete":
                report["output_bytes"] = Path(state["output"]).stat().st_size
            write(under(base, f"jobs/{job}.json"), report)
            require(read(under(base, f"jobs/{job}.json")) == report, "云端回执写入不完整。")
            write(receipt, report)
            announce({"status":state["status"], "job":job})
    except BaseException as exc:
        # Never return shell output, private URLs, prompt text or provider tokens through status.
        report.update(status="failed", reason=getattr(exc, "code", type(exc).__name__))
        if isinstance(exc, Error):
            report["error"] = str(exc)[:320]
        write(receipt, report)
        announce({"status":"failed", "reason":report["reason"]})
        return 2
    return 0
