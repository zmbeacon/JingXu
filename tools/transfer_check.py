"""Cross-process offline recovery proof with real block sizes and deterministic, non-model bytes.

Starts its own disposable child for each phase. It never terminates a user process.
"""

from __future__ import annotations

import argparse
import hashlib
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
sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))
from jx import VERSION, chunks
from jx.files import file_digest, now, read, require, write
from jx.weight_cache import WEIGHT_BLOCK, cache_model

MIB = 1024**2
VIDEO = chunks.CHUNK_SIZE * 3 + 71
WEIGHTS = WEIGHT_BLOCK * 2 + 1731


def make_bytes(pos, count):
    # A short varying pattern, byte-aligned across requests of any length.
    return bytes([(pos // MIB * 137 + 21) % 251]) * count


def fill(pos, count):
    result = bytearray()
    while count > 0:
        n = min(MIB - pos % MIB, count)
        result.extend(make_bytes(pos, n))
        pos += n
        count -= n
    return bytes(result)


def identities(size, block):
    whole = hashlib.sha256()
    pieces = []
    for start in range(0, size, block):
        part = hashlib.sha256()
        for i in range(start, min(size, start + block), MIB):
            raw = make_bytes(i, min(size - i, MIB))
            part.update(raw)
            whole.update(raw)
        pieces.append(part.hexdigest())
    return whole.hexdigest(), pieces


class FakeRange:
    def __init__(self, start):
        self.pos = start
        self.status = 206 if start else 200
        self.headers = {"Content-Length": str(WEIGHTS - start)}
        if start:
            self.headers["Content-Range"] = f"bytes {start}-{WEIGHTS - 1}/{WEIGHTS}"

    def read(self, n):
        result = fill(self.pos, n)
        self.pos += len(result)
        return result

    def close(self):
        pass


def worker(name, folder, phase):
    config = read(folder / "simulation.json")
    require(config.get("scope") == "jingxu.transfer-simulation", "需要独立测试目录。")
    offsets = []
    if name == "film":

        def fetch(start, count):
            offsets.append(start)
            return fill(start, count)

        def update(info):
            if phase == 1 and info["verified_chunks"] >= 2:
                os._exit(74)

        target = folder / "film.fixture"
        record = chunks.receive_file(
            target, VIDEO, config["film"], fetch, blocks=config["video_parts"], progress=update
        )
    else:

        def open_range(start):
            offsets.append(start)
            return FakeRange(start)

        def update(info):
            if phase == 1 and info["saved_bytes"] >= WEIGHT_BLOCK:
                os._exit(74)

        target = folder / f"ephemeral-{phase}" / "loaded.fixture"
        record = cache_model(
            target,
            folder / "fake-drive" / "cache.fixture",
            WEIGHTS,
            config["model"],
            open_range,
            lambda: None,
            update,
        )
    record.update(offsets=offsets, verified=file_digest(target) == config[name], pid=os.getpid())
    print(json.dumps(record), flush=True)


def verify(report, directory):
    require(report.suffix == ".json" and not report.exists(), "请指定新的 JSON 输出文件。")
    directory.mkdir(parents=True, exist_ok=True)
    require(shutil.disk_usage(directory).free > 1024**3, "请在超过 1 GiB 可用空间的目录内进行临时试验。")
    summary = {
        "version": VERSION,
        "scenario": "本地模拟中断。使用合成字节，未下载模型或连接外部服务。",
        "contacted": False,
        "started": now(),
    }
    with tempfile.TemporaryDirectory(dir=directory, prefix="jx-transfer-") as temp:
        folder = Path(temp)
        movie, parts = identities(VIDEO, chunks.CHUNK_SIZE)
        model, _ = identities(WEIGHTS, WEIGHT_BLOCK)
        write(
            folder / "simulation.json",
            {"scope": "jingxu.transfer-simulation", "film": movie, "video_parts": parts, "model": model},
        )
        for name in ("film", "model"):
            ids = []
            for i in (1, 2):
                args = [
                    sys.executable,
                    "-B",
                    Path(__file__).resolve(),
                    "--worker",
                    name,
                    "--phase",
                    str(i),
                    "--directory",
                    folder,
                ]
                with subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf8",
                ) as p:
                    ids.append(p.pid)
                    try:
                        stdout, stderr = p.communicate(timeout=90)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.communicate()
                        raise
                    require(
                        p.returncode == (74 if i == 1 else 0),
                        f"子进程状态不符 {p.returncode} {stderr[-600:]}",
                    )
                if i == 1 and name == "film":
                    partial = next((folder / ".transfer").glob("*.part"))
                    require(partial.stat().st_size == 2 * chunks.CHUNK_SIZE, "分块落盘数不符。")
                    with partial.open("r+b") as stream:
                        stream.seek(919)
                        stream.write(b"damaged")
            result = json.loads(stdout)
            require(result["verified"] and result.pop("pid") == ids[-1], "未获得独立恢复结果。")
            if name == "film":
                expect = [0, 2 * chunks.CHUNK_SIZE, 3 * chunks.CHUNK_SIZE]
                require(
                    result["offsets"] == expect and result["reused"] == chunks.CHUNK_SIZE,
                    "坏块恢复范围不符。",
                )
            else:
                require(
                    result["offsets"] == [WEIGHT_BLOCK] and result["reused"] == WEIGHT_BLOCK,
                    "缓存恢复起点不符。",
                )
            summary[name] = dict(result, first_process_interrupted=True, second_process_verified=True)
            print(name, result, flush=True)
    summary.update(finished=now(), status="passed", test_files_removed=True)
    write(report, summary)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="离线分块恢复测试，不操作真实数据。")
    ap.add_argument("--worker", choices=["film", "model"], help=argparse.SUPPRESS)
    ap.add_argument("--phase", type=int, choices=[1, 2], help=argparse.SUPPRESS)
    ap.add_argument("--directory", type=Path, required=True)
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    if args.worker:
        worker(args.worker, args.directory, args.phase)
    else:
        require(args.report, "需要指定 --report。")
        verify(args.report, args.directory)
