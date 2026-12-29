"""Provisioning for an explicitly authorized, disposable GPU VM. No import-time activity."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

from . import media
from .files import Error, file_digest, require, under
from .graph import COMFY_REV, MODEL_REPO, MODEL_REV, files_for


def remaining(until, reserve=0):
    left = until - time.monotonic() - reserve
    require(left > 1, "本批次时间不足，已停止派发。", "budget")
    return left


def inspect_vm(plan, temp, until):
    media.binaries()
    result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                             "--format=csv,noheader,nounits"], capture_output=True,
                            text=True, timeout=min(30, remaining(until)), check=True)
    device, memory = result.stdout.splitlines()[0].rsplit(",", 1)
    vram = int(memory.strip())
    require("A100" in device and vram >= 38000, "实际机器不是预期的 A100，已停止。", "wrong_machine")
    free = shutil.disk_usage(temp).free
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    need = sum(row[1] for row in files_for(plan).values()) + 12_000_000_000
    require(free >= need, f"临时盘至少需要约 {need/1e9:.1f} GB 空间。", "low_disk")
    return {"gpu": device, "vram_mib": vram, "host_ram_gb": round(ram / 1e9, 1),
            "scratch_free_gb": round(free / 1e9, 1)}


def setup(temp, until):
    """Install only in the fresh job directory, never into the user's machine or Drive."""
    require(os.environ.get("JINGXU_OFFLINE")!="1","当前离线锁已开启。","offline")
    temp = Path(temp)
    checkout = temp / "engine"
    venv = temp / "venv"
    checkout.mkdir()
    python = venv / "bin" / "python"
    log = temp / "provision.log"

    def command(*args):
        with log.open("ab") as handle:
            result = subprocess.run(args, cwd=checkout, stdout=handle, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, timeout=remaining(until, 30),
                                    env={**os.environ, "GIT_TERMINAL_PROMPT":"0", "PIP_DISABLE_PIP_VERSION_CHECK":"1"})
            require(not result.returncode, f"云端准备失败（{Path(args[0]).name}）。", "setup_failed")
    command("git", "init", "--quiet")
    command("git", "fetch", "--depth=1", "https://github.com/Comfy-Org/ComfyUI.git", COMFY_REV)
    command("git", "checkout", "--detach", COMFY_REV)
    command(sys.executable, "-m", "venv", "--system-site-packages", venv)
    command(python, "-m", "pip", "install", "--no-cache-dir", "-r", "requirements.txt")
    command(python, "-c", "import torch; assert torch.cuda.is_available(), 'CUDA unavailable'")
    return checkout, python


def checked_copy(source, dest, size, digest, until):
    dest.parent.mkdir(exist_ok=True, parents=True)
    partial = dest.with_name(f".{uuid.uuid4().hex}.part")
    try:
        with partial.open("xb") as out:
            total = 0
            while True:
                remaining(until, 15)
                block = source.read(4*1024**2)
                if not block:
                    break
                total += len(block)
                require(total <= size, "模型文件超出预期大小。", "bad_model")
                out.write(block)
        require(total == size and file_digest(partial) == digest,
                f"模型文件校验失败 {dest.name}。", "bad_model")
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)


def prepare_weights(plan, model_dir, cache, until, notify):
    require(os.environ.get("JINGXU_OFFLINE")!="1","当前离线锁已开启。","offline")
    for key, (name, size, digest) in files_for(plan).items():
        notify({"phase":"model", "part":key, "bytes":size})
        dest = under(model_dir, name)
        cached = under(cache, name) if cache else None
        if cached and cached.is_file() and cached.stat().st_size == size:
            with cached.open("rb") as existing:
                checked_copy(existing, dest, size, digest, until)
            continue
        source = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REV}/{name}"
        with urllib.request.urlopen(source, timeout=min(90, remaining(until, 20))) as response:
            checked_copy(response, dest, size, digest, until)
        if cached:
            require(not cached.exists(), f"已有缓存大小错误 {name}，需隔离后再试。", "bad_model")
            with dest.open("rb") as src:
                checked_copy(src, cached, size, digest, until)
