"""Private ComfyUI transport, used on the GPU runtime only."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import media
from .continuity import convert_ref, tail_pair
from .estimates import profile
from .files import Error, require, under
from .graph import COMFY_REV, MODEL_REV, check_nodes, graph
from .plan import FORMATS


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Error("生成服务返回了意外重定向。", "comfy_rejected")


class PrivateAPI:
    def __init__(self, port):
        self.url = f"http://127.0.0.1:{int(port)}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, endpoint, body=None, timeout=20):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
        require(endpoint.startswith("/") and ".." not in endpoint, "无效的本机请求路径。")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.url + endpoint, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with self.opener.open(req, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise Error(
                f"本机生成服务拒绝请求 {endpoint}（HTTP {exc.code}）。核对节点和参数。", "comfy_rejected"
            ) from exc
        except (ValueError, OSError) as exc:
            raise Error("本机生成服务状态不明，不能自动重投。", "comfy_unconfirmed") from exc


def select_output(record, folder, prefix):
    """Accept only a new SaveVideo file in the private output directory."""
    status = record.get("status", {})
    if status.get("status_str") == "error":
        details = status.get("messages", [])
        kind = "生成服务报告错误"
        for row in details:
            if isinstance(row, list) and len(row) > 1 and isinstance(row[1], dict):
                candidate = row[1].get("exception_type", "")
                if re.fullmatch(r"[\w.]+", str(candidate)):
                    kind = candidate
        raise Error(f"H3 渲染失败（{kind}），请核对显存和节点。", "h3_error")
    saved = record.get("outputs", {}).get("save", {})
    paths = []
    for group in ("images", "videos", "gifs"):
        for entry in saved.get(group, []):
            if not isinstance(entry, dict) or entry.get("type", "output") != "output":
                continue
            file = entry.get("filename", "")
            require(
                isinstance(file, str)
                and Path(file).name == file
                and not entry.get("subfolder")
                and file.startswith(prefix),
                "拒绝读取本任务之外的输出路径。",
                "untrusted_output",
            )
            if file.lower().endswith(".mp4"):
                paths.append(under(folder, file))
    require(len(paths) == 1 and paths[0].is_file(), "生成服务没有返回唯一的 MP4。", "missing_video")
    return paths[0]


class Engine:
    def __init__(self, checkout, python, runtime, until):
        self.home, self.python, self.runtime = checkout, python, runtime
        self.until = until
        self.input = runtime / "input"
        self.output = runtime / "output"
        self.api = None
        self.process = None
        self.catalog = {}
        self.log = None

    def __enter__(self):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "离线模式不能启动模型服务。", "offline")
        self.input.mkdir(parents=True, exist_ok=True)
        self.output.mkdir(parents=True, exist_ok=True)
        port = free_port()
        self.api = PrivateAPI(port)
        self.log = (self.runtime / "engine.log").open("ab")
        cmd = [
            str(self.python),
            str(self.home / "main.py"),
            "--listen",
            "127.0.0.1",
            "--port",
            str(port),
            "--disable-auto-launch",
            "--disable-all-custom-nodes",
            "--disable-metadata",
            "--offline",
            "--input-directory",
            str(self.input),
            "--output-directory",
            str(self.output),
        ]
        try:
            self.process = subprocess.Popen(
                cmd, cwd=self.home, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
            )
            boot = min(self.until, time.monotonic() + 240)
            while time.monotonic() < boot:
                require(self.process.poll() is None, "ComfyUI 启动失败，请检查依赖和驱动。", "comfy_boot")
                try:
                    self.api.request("/system_stats", timeout=3)
                    self.catalog = self.api.request("/object_info", timeout=60)
                    return self
                except Error as exc:
                    if exc.code != "comfy_unconfirmed":
                        raise
                    time.sleep(2)
            raise Error("ComfyUI 启动超时。", "comfy_boot")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=15)
        if self.log:
            self.log.close()

    def __exit__(self, *args):
        self.close()

    def execute(self, payload, prefix):
        check_nodes(self.catalog, payload)
        token = str(uuid.uuid4())
        reply = self.api.request(
            "/prompt", {"prompt": payload, "client_id": token, "prompt_id": token}, timeout=60
        )
        pid = reply.get("prompt_id")
        require(
            isinstance(pid, str) and pid == token and not reply.get("node_errors"),
            "ComfyUI 没有接受完整工作流。",
            "comfy_rejected",
        )
        # Never resubmit an ambiguous POST. Polling can be repeated safely.
        failures = 0
        while time.monotonic() < self.until:
            if self.process:
                require(self.process.poll() is None, "生成服务已退出。", "comfy_closed")
            try:
                state = self.api.request("/history/" + pid)
                failures = 0
            except Error as exc:
                failures += 1
                if exc.code != "comfy_unconfirmed" or failures > 3:
                    raise
                state = {}
            if pid in state:
                return select_output(state[pid], self.output, prefix)
            time.sleep(2)
        raise Error("达到本次运行的安全时间上限。", "budget")


class H3:
    kind = "h3"

    def __init__(self, plan, assets, engine):
        self.plan, self.assets, self.engine = plan, Path(assets), engine
        self.measurements = []
        self.size = FORMATS[plan["aspect"]][plan["quality"]]
        self.lengths = {s["id"]: s["frames"] for s in plan["shots"]}

    def identity(self, shot, index):
        return {"comfy": COMFY_REV, "model": MODEL_REV, "workflow": 1, "canvas": self.plan["canvas"]}

    def source(self, shot, index, previous, work):
        names = {}
        prefix = "jx_" + uuid.uuid4().hex[:20]

        def stage(role, path):
            file = prefix + "_" + role + Path(path).suffix.lower()
            target = under(self.engine.input, file)
            with target.open("xb") as output:
                names[role] = file
                with Path(path).open("rb") as source:
                    shutil.copyfileobj(source, output, length=1024**2)

        try:
            if shot["join"] == "motion":
                require(previous is not None, "运动接续缺少前一段。")
                tail, track = tail_pair(
                    previous,
                    self.lengths[shot["parent"]],
                    shot["guide_frames"],
                    self.plan["canvas"],
                    work,
                    shot["guide_sound"],
                )
                stage("bridge", tail)
                if track:
                    stage("bridge_audio", track)
            elif previous is not None:
                image = work / "tail.png"
                media.tail_frame(previous, self.lengths[shot["parent"]], image)
                stage("first", image)
            for key in ("first", "last"):
                if shot[key]:
                    stage(key, under(self.assets, shot[key]))
            for i, ref in enumerate(shot["refs"]):
                stage(f"ref{i}", under(self.assets, ref))
            for typ in ("video", "audio"):
                for idx, ref in enumerate(shot.get(typ + "s", [])):
                    stage(f"{typ}{idx}", convert_ref(under(self.assets, ref), work, typ, idx))
            request = graph(shot, self.plan["canvas"], names, prefix)
            started = time.monotonic()
            rendered = self.engine.execute(request, prefix)
            if self.kind == "h3":
                self.measurements.append(
                    {
                        "profile": profile(shot, self.plan["canvas"]),
                        "id": shot["id"],
                        "raw_frames": shot["raw_frames"],
                        "seconds": max(0.001, round(time.monotonic() - started, 3)),
                    }
                )
        finally:
            for file in names.values():
                under(self.engine.input, file).unlink(missing_ok=True)
        dest = work / "model.mp4"
        shutil.move(str(rendered), str(dest))
        return dest
