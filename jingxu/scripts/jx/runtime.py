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
from .weight_cache import cache_model


def remaining(until, reserve=0):
    left = until - time.monotonic() - reserve
    require(left > 1, "本批次时间不足，已停止派发。", "budget")
    return left


def inspect_vm(plan, temp, until):
    media.binaries()
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=min(30, remaining(until)),
        check=True,
    )
    device, memory = result.stdout.splitlines()[0].rsplit(",", 1)
    vram = int(memory.strip())
    require("A100" in device and vram >= 38000, "实际机器不是预期的 A100，已停止。", "wrong_machine")
    free = shutil.disk_usage(temp).free
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    # Check weights only for the shots a batch actually reaches. A cached edit
    # may require no project-specific model files at all.
    need = 12_000_000_000
    require(free >= need, f"临时盘至少需要约 {need / 1e9:.1f} GB 空间。", "low_disk")
    return {
        "gpu": device,
        "vram_mib": vram,
        "host_ram_gb": round(ram / 1e9, 1),
        "scratch_free_gb": round(free / 1e9, 1),
    }


def setup(temp, until):
    """Install only in the fresh job directory, never into the user's machine or Drive."""
    require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
    temp = Path(temp)
    checkout = temp / "engine"
    venv = temp / "venv"
    checkout.mkdir()
    python = venv / "bin" / "python"
    log = temp / "provision.log"

    def command(*args):
        with log.open("ab") as handle:
            try:
                result = subprocess.run(
                    args,
                    cwd=checkout,
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    timeout=remaining(until, 30),
                    env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
                )
            except subprocess.TimeoutExpired as exc:
                raise Error("环境准备已用完本批预留时间。", "budget") from exc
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
                block = source.read(4 * 1024**2)
                if not block:
                    break
                total += len(block)
                require(total <= size, "模型文件超出预期大小。", "bad_model")
                out.write(block)
        require(
            total == size and file_digest(partial) == digest,
            f"模型文件校验失败 {dest.name}。",
            "bad_model",
        )
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)


def prepare_weights(plan, model_dir, cache, until, notify, *, loaded=()):
    require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
    needed = {key: row for key, row in files_for(plan).items() if key not in loaded}
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    minimum = sum(row[1] for row in needed.values()) + 12_000_000_000
    require(
        shutil.disk_usage(model_dir).free >= minimum,
        f"加载本镜所需权重和剪辑至少需要约 {minimum / 1e9:.1f} GB 临时空间。",
        "low_disk",
    )
    for key, (name, size, digest) in needed.items():
        notify({"phase": "model", "part": key, "bytes": size})
        dest = under(model_dir, name)
        cached = under(cache, name) if cache else None
        source = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REV}/{name}"

        def get_range(start, url=source):
            require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
            headers = {"Accept-Encoding": "identity"}
            if start:
                headers["Range"] = f"bytes={start}-"
            req = urllib.request.Request(url, headers=headers)
            return urllib.request.urlopen(req, timeout=min(90, remaining(until, 20)))

        if cached:
            cache_model(
                dest,
                cached,
                size,
                digest,
                get_range,
                lambda: remaining(until, 20),
                lambda state, current=key: notify({"phase": "weight_cache", "part": current, **state}),
            )
        else:
            with get_range(0) as response:
                checked_copy(response, dest, size, digest, until)
