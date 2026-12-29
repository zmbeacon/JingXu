"""Opt-in local client for the official google-colab-cli. Preview never calls it."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import VERSION
from .files import (Error, asset, canonical, exclusive, file_digest, fingerprint, integer, now,
                    number, read, require, under, write)
from .graph import COMFY_REV, MODEL_REV, files_for
from .plan import compile_plan, project_dir

MAX_BUNDLE = 32*1024**2
MAX_FETCH = 32*1024**2


def preview(plan):
    parts = files_for(plan)
    return {"mode": "offline", "contacted": False, "project": plan["project"],
            "revision": plan["revision"], "gpu": "A100", "high_memory": True,
            "image_bytes": sum(m["bytes"] for m in plan["files"].values()),
            "weight_bytes": sum(row[1] for row in parts.values()),
            "models": [row[0] for row in parts.values()],
            "engine_commit": COMFY_REV, "models_revision": MODEL_REV,
            "folder": "MyDrive/JingXu/" + plan["project"], "jobs": len(plan["shots"]),
            "notice": "仅离线预览。未登录、未申请显卡、未挂载云盘、未下载模型。"}


def package(path, manifest, plan, name, limit, cache):
    spec = read(manifest)
    base = Path(manifest).resolve().parent
    require(compile_plan(spec, base)["revision"] == plan["revision"], "打包时制作单已变化。")
    require(re.fullmatch("jx-[0-9a-f]{16}", name), "无效作业名。")
    settings = {"job": name, "limit": limit, "cache": cache, "version": VERSION,
                "files": plan["files"], "revision": plan["revision"]}
    require(sum(f["bytes"] for f in plan["files"].values()) <= MAX_BUNDLE,
            "本版上传的全部图片请控制在 32 MiB 以内。", "bundle_size")
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("__main__.py", "from jx.worker import entry\nraise SystemExit(entry())\n")
        for src in sorted(Path(__file__).parent.glob("*.py")):
            require(not src.is_symlink(), "脚本目录不允许符号链接。")
            z.write(src, "jx/" + src.name)
        z.writestr("input/project.json", canonical(spec))
        z.writestr("input/settings.json", canonical(settings))
        sent = set()
        for rel, item in plan["files"].items():
            digest = item["sha256"]
            if digest not in sent:
                source = asset(base, rel)
                require(file_digest(source) == digest, "图片在打包时发生改变。")
                z.write(source, "input/blobs/" + digest)
                sent.add(digest)
    require(path.stat().st_size <= MAX_BUNDLE, "作业包超过 32 MiB，未开机。", "bundle_size")


def usage(raw):
    clean = re.sub(r"\x1b\[[0-9;]*m", "", raw)

    def value(label):
        result = re.search(rf"{label}\s*:\s*([0-9]+(?:\.[0-9]+)?)", clean, re.I)
        require(result, f"无法识别用量字段 {label}，已停下。", "usage_unknown")
        return float(result.group(1))

    return {"balance": value("Current balance"), "rate": value("Usage rate"),
            "active": int(value("Active assignments"))}


class Official:
    def __init__(self):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
        require(os.name != "nt", "Google CLI 尚未正式支持原生 Windows。请在已配置的 WSL2/Linux 里执行。", "needs_wsl")
        self.exe = shutil.which("colab")
        require(self.exe, "未找到 Google Colab CLI，请参阅首次使用说明。", "needs_cli")

    def __call__(self, *args, timeout):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
        require(timeout > 0, "已到运行上限。", "budget")
        try:
            # Authentication is interactive. Do not copy any authorization flow into task logs.
            terminal = args[0] == "drivemount"
            r = subprocess.run([self.exe, *map(str, args)], timeout=timeout,
                               stdout=sys.stderr if terminal else subprocess.PIPE,
                               stderr=sys.stderr if terminal else subprocess.PIPE,
                               stdin=None if terminal else subprocess.DEVNULL,
                               env={**os.environ,"NO_COLOR":"1","PYTHONUTF8":"1"})
        except subprocess.TimeoutExpired as exc:
            raise Error(f"Colab {args[0]} 等待超时。先核对原作业，避免重复执行。", "cloud_timeout") from exc
        if r.returncode:
            raise Error(f"Google CLI 的 {args[0]} 操作未成功。检查授权、余额和机器状态。", "cloud_cli")
        return (r.stdout or b"").decode("utf-8", "replace")


def launcher(job, digest, seconds):
    # Only validated ASCII identifiers enter the bootstrap. User text stays in JSON.
    require(re.fullmatch("jx-[a-f0-9]{16}", job) and re.fullmatch("[a-f0-9]{64}", digest),
            "启动参数不合法。")
    integer(seconds, 1, 86400, "seconds")
    return f"""import hashlib, os, pathlib, subprocess, sys
jx_zip = pathlib.Path('/content/{job}.pyz')
if hashlib.sha256(jx_zip.read_bytes()).hexdigest() != '{digest}':
    raise RuntimeError('JingXu transfer check failed')
jx_process = subprocess.run([sys.executable, '-u', str(jx_zip)],
    env=dict(os.environ, JINGXU_JOB='{job}', JINGXU_SECONDS='{seconds}'),
    timeout={seconds+10})
print('JX_EXIT', jx_process.returncode)
"""


def _active(client, name):
    listing = client("sessions", timeout=35)
    if "No active sessions" in listing:
        return False
    names = re.findall(r"^\[([^\]]+)\]\s+\S+\s*\|\s*Hardware", listing, re.M)
    require(names, "无法确认运行时列表，请在账号里核对。", "cleanup_unknown")
    return name in names


def _cleanup(client, name, created):
    # For an ambiguous creation, only a positive name match permits teardown.
    if created or _active(client, name):
        client("stop", "-s", name, timeout=120)
    require(not _active(client, name), f"请核对 {name} 的释放状态。", "cleanup_unknown")


def run(manifest, plan, *, execute, allow_drive, accept_h3, max_cu, minutes=90, limit=None,
        cache=False, fetch=False, client=None):
    if not execute:
        return preview(plan)
    require(allow_drive and accept_h3, "真实运行需要明确同意 Drive 挂载并确认 H3 授权。", "approval_required")
    max_cu = number(max_cu, .1, 10000, "本次 CU 上限")
    minutes = integer(minutes, 3, 1440, "本次最长分钟数")
    if limit is not None:
        integer(limit, 1, 450, "新镜头上限")
    if client is None:
        client = Official()
    base = project_dir(manifest, plan)
    root = under(base, "cloud")
    with exclusive(root), tempfile.TemporaryDirectory(prefix="jx-run-") as tmp:
        path = under(root, "latest.json")
        last = read(path) if path.exists() else {}
        if last.get("released") is False:
            prev = last.get("job", "")
            require(isinstance(prev, str) and re.fullmatch(r"jx-[0-9a-f]{16}", prev), "前次任务记录异常。")
            require(not _active(client, prev), f"先检查原任务 {prev}，避免重复开机。", "active_previous")
        tmp = Path(tmp)
        name = "jx-" + uuid.uuid4().hex[:16]
        archive = tmp / (name + ".pyz")
        remote = f"/content/{name}"
        package(archive, manifest, plan, name, limit, cache)
        start = usage(client("usage", timeout=45))
        require(start["balance"] >= max_cu, "余额低于本次申请的 CU 上限，未开机。", "budget")
        state = {"job": name, "revision": plan["revision"], "version": VERSION,
                 "status":"allocating", "released":False, "max_cu":max_cu, "minutes":minutes,
                 "initial":start, "started":now()}
        write(path, state)
        created = False
        try:
            begin = time.monotonic()
            client("new", "-s", name, "--gpu", "A100", "--high-mem", timeout=min(600, minutes*60))
            created = True
            running = usage(client("usage", timeout=45))
            require(running["rate"] > 0 and running["active"] > 0, "实际扣费速率尚不可知。", "usage_unknown")
            # Account-wide rate deliberately gives a conservative cap if other sessions exist.
            until = begin + min(minutes*60, (max_cu*3600/running["rate"])*.95)

            def left(reserve=0):
                n = int(until - time.monotonic() - reserve)
                require(n > 0, "剩余时间不足，释放本次显卡。", "budget")
                return n

            state.update(status="uploading", account=running)
            write(path, state)
            client("drivemount", "-s", name, timeout=min(420, left(90)))
            client("upload", "-s", name, archive, remote+".pyz", timeout=min(240, left(90)))
            snippet = tmp / "launch.py"
            snippet.write_text(launcher(name, file_digest(archive), left(75)), encoding="utf-8")
            state.update(status="running")
            write(path, state)
            client("exec", "-s", name, "-f", snippet, "--timeout", str(left(45)), timeout=left(35))
            report_path = tmp / "receipt.json"
            client("download", "-s", name, remote+".json", report_path, timeout=min(60, left(15)))
            report = read(report_path)
            require(report.get("job") == name, "云端回执编号不匹配。", "bad_receipt")
            require(report.get("status") in ("complete", "paused"),
                    f"云端未完成。{report.get('error', report.get('reason', '未返回结果'))}", "worker_error")
            require(report["revision"] == plan["revision"], "云端回执版本不符。", "bad_receipt")
            state.update(status=report["status"], report=report)
            state["message"] = "成果保存在 Google Drive。" if report["status"] == "complete" else "已分批保存，可继续。"
            if fetch and report["status"] == "complete":
                remote_file = report["output"]
                root_prefix = f"/content/drive/MyDrive/JingXu/{plan['project']}/h3/exports/"
                require(remote_file.startswith(root_prefix) and
                        re.fullmatch(r"film-[a-f0-9-]+\.mp4", remote_file[len(root_prefix):]),
                        "成片路径异常。", "bad_receipt")
                if report["output_bytes"] <= MAX_FETCH and until - time.monotonic() > 45:
                    local = under(root, name + ".mp4")
                    tmpfile = under(root, name + ".download")
                    client("download", "-s", name, remote_file, tmpfile, timeout=min(120, left(15)))
                    require(file_digest(tmpfile) == report["sha256"], "成片下载校验失败，云盘原件仍在。", "bad_delivery")
                    tmpfile.replace(local)
                    state["local"] = str(local)
                else:
                    state["message"] = "传输时间不足或超过单文件 32 MiB，已保存在 Drive，不强行下载。"
        except BaseException as exc:
            state.update(status="unconfirmed" if not state.get("report") else "delivery_issue",
                         reason=getattr(exc, "code", type(exc).__name__))
            raise
        finally:
            try:
                _cleanup(client, name, created)
                state["released"] = True
            except (Exception, KeyboardInterrupt) as exc:
                state["cleanup"] = f"未确认显卡已释放。请立即在 Colab 检查 {name}。"
                raise Error(state["cleanup"], "cleanup_unknown") from exc
            finally:
                state["ended"] = now()
                write(path, state)
                write(under(root, name + ".json"), state)
        return state
