"""Opt-in local client for the official google-colab-cli. Preview never calls it."""

from __future__ import annotations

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

from . import VERSION, estimates
from .files import (
    Error,
    asset,
    canonical,
    exclusive,
    file_digest,
    fingerprint,
    integer,
    now,
    number,
    read,
    require,
    under,
    write,
)
from .graph import COMFY_REV, MODEL_REV, files_for
from .continuity import validate_for_upload
from .plan import compile_plan, project_dir
from .delivery import deliver
from .observer import Budget, Observer
from .production import wants_pause

MAX_BUNDLE = 32 * 1024**2


def preview(
    plan,
    *,
    max_cu=None,
    minutes=90,
    limit=None,
    cache=False,
    fetch=False,
    review_copy=True,
    local_mib=32,
    stills_only=False,
):
    """Bind approval to the effective plan, billing envelope, copies and model versions."""
    require(not plan.get("sources"), "本地素材清单只用于 edit，不能提交到云端生成。")
    parts = files_for(plan)
    minutes = integer(minutes, 3, 1440, "最长分钟数")
    if limit is not None:
        integer(limit, 1, 450, "新镜头上限")
    if max_cu is not None:
        max_cu = number(max_cu, 0.1, 10000, "本次 CU 上限")
    integer(local_mib, 1, 8192, "回传 MiB")
    require(review_copy or not stills_only, "--no-review 不能与 --stills-only 同时指定。")
    if not all(type(v) is bool for v in (cache, fetch, review_copy, stills_only)):
        raise Error("缓存和回传开关必须使用 true 或 false。")
    refs = sum(item["bytes"] for item in plan["files"].values())
    require(refs <= MAX_BUNDLE, "上传的全部参考素材请控制在 32 MiB 以内。", "bundle_size")
    scope = {
        "revision": plan["revision"],
        "version": VERSION,
        "gpu": "A100",
        "high_memory": True,
        "project": plan["project"],
        "folder": "MyDrive/JingXu/" + plan["project"],
        "engine_commit": COMFY_REV,
        "models_revision": MODEL_REV,
        "max_cu": max_cu,
        "minutes": minutes,
        "limit": limit,
        "cache_models": cache,
        "fetch": fetch,
        "review_copy": review_copy,
        "stills_only": stills_only,
        "local_mib": local_mib,
    }
    scope["approval_id"] = fingerprint(scope)[:24] if max_cu is not None else None
    projection = estimates.forecast(plan, minutes=minutes, max_cu=max_cu, limit=limit)
    return {
        "mode": "offline",
        "contacted": False,
        **scope,
        "default_scenario": estimates.summary(projection),
        "image_bytes": sum(item["bytes"] for item in plan["files"].values() if "kind" not in item),
        "reference_bytes": refs,
        "upload_notice": "作业包会带入制作单与引用的原文件。若只需要视频画面，先用 prepare 另存无声参考。",
        "reference_files": list(plan["files"]),
        "weight_bytes": sum(row[1] for row in parts.values()),
        "models": [row[0] for row in parts.values()],
        "jobs": len(plan["shots"]),
        "billing_note": "预算按账号总用量估计，预留 5% 并受时间限制。用量显示有延迟，无法保证服务商实际扣费上限。",
        "notice": "仅离线预览。未登录、未申请显卡、未挂载云盘、未下载模型。",
        "next": "拟执行前须提供 --max-cu 生成确认编号。确认后方可使用相同参数和 --confirm 编号。",
    }


def package(path, manifest, plan, name, limit, cache):
    require(not plan.get("sources"), "含有本地成片的项目不能打包为模型任务。")
    spec = read(manifest)
    base = Path(manifest).resolve().parent
    require(compile_plan(spec, base)["revision"] == plan["revision"], "打包时制作单已变化。")
    require(re.fullmatch("jx-[0-9a-f]{16}", name), "无效作业名。")
    settings = {
        "job": name,
        "limit": limit,
        "cache": cache,
        "version": VERSION,
        "files": plan["files"],
        "revision": plan["revision"],
    }
    require(
        sum(f["bytes"] for f in plan["files"].values()) <= MAX_BUNDLE,
        "上传的全部参考素材请控制在 32 MiB 以内。",
        "bundle_size",
    )
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("__main__.py", "from jx.worker import entry\nraise SystemExit(entry())\n")
        modules = (
            "__init__",
            "worker",
            "comfy",
            "files",
            "graph",
            "media",
            "plan",
            "continuity",
            "chunks",
            "production",
            "runtime",
            "screening",
            "slate",
            "weight_cache",
            "estimates",
        )
        for module in modules:
            src = Path(__file__).with_name(module + ".py")
            require(not src.is_symlink(), "脚本目录不允许符号链接。")
            z.write(src, "jx/" + src.name)
        z.write(Path(__file__).with_name("review_page.html"), "jx/review_page.html")
        z.writestr("input/project.json", canonical(spec))
        z.writestr("input/settings.json", canonical(settings))
        sent = set()
        for rel, item in plan["files"].items():
            digest = item["sha256"]
            if digest not in sent:
                source = asset(base, rel)
                require(file_digest(source) == digest, "素材在打包时发生改变。")
                try:
                    validate_for_upload(source, item.get("kind", "image"))
                except Error as exc:
                    raise Error(
                        f"参考素材 {rel} 本地解码检查失败。{str(exc)[:180]}", "bad_reference"
                    ) from exc
                z.write(source, "input/blobs/" + digest)
                sent.add(digest)
    require(path.stat().st_size <= MAX_BUNDLE, "作业包超过 32 MiB，未开机。", "bundle_size")
    with zipfile.ZipFile(path) as zip_in:
        import hashlib

        require(zip_in.testzip() is None, "本次作业包回读失败。", "bad_bundle")
        for digest in sent:
            check = hashlib.sha256(zip_in.read("input/blobs/" + digest)).hexdigest()
            require(digest == check, "素材在写入作业包时发生改变。", "changed_media")


def usage(raw):
    clean = re.sub(r"\x1b\[[0-9;]*m", "", raw)

    def value(label):
        result = re.search(rf"{label}\s*:\s*([0-9]+(?:\.[0-9]+)?)", clean, re.I)
        require(result, f"无法识别用量字段 {label}，已停下。", "usage_unknown")
        return float(result.group(1))

    return {
        "balance": value("Current balance"),
        "rate": value("Usage rate"),
        "active": int(value("Active assignments")),
    }


class Official:
    def __init__(self):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
        require(
            os.name != "nt",
            "Google CLI 尚未正式支持原生 Windows。请在已配置的 WSL2/Linux 里执行。",
            "needs_wsl",
        )
        self.exe = shutil.which("colab")
        require(self.exe, "未找到 Google Colab CLI，请参阅首次使用说明。", "needs_cli")

    def __call__(self, *args, timeout):
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
        require(timeout > 0, "已到运行上限。", "budget")
        try:
            # Authentication is interactive. Do not copy any authorization flow into task logs.
            terminal = args[0] == "drivemount"
            r = subprocess.run(
                [self.exe, *map(str, args)],
                timeout=timeout,
                stdout=sys.stderr if terminal else subprocess.PIPE,
                stderr=sys.stderr if terminal else subprocess.PIPE,
                stdin=None if terminal else subprocess.DEVNULL,
                env={**os.environ, "NO_COLOR": "1", "PYTHONUTF8": "1"},
            )
        except subprocess.TimeoutExpired as exc:
            raise Error(
                f"Colab {args[0]} 等待超时。先核对原作业，避免重复执行。", "cloud_timeout"
            ) from exc
        if r.returncode:
            raise Error(f"Google CLI 的 {args[0]} 操作未成功。检查授权、余额和机器状态。", "cloud_cli")
        return (r.stdout or b"").decode("utf-8", "replace")


def launcher(job, digest, seconds):
    # Only validated ASCII identifiers enter the bootstrap. User text stays in JSON.
    require(
        re.fullmatch("jx-[a-f0-9]{16}", job) and re.fullmatch("[a-f0-9]{64}", digest), "启动参数不合法。"
    )
    integer(seconds, 1, 86400, "seconds")
    return f"""import hashlib, os, pathlib, subprocess, sys
jx_zip = pathlib.Path('/content/{job}.pyz')
if hashlib.sha256(jx_zip.read_bytes()).hexdigest() != '{digest}':
    raise RuntimeError('JingXu transfer check failed')
jx_process = subprocess.run([sys.executable, '-u', str(jx_zip)],
    env=dict(os.environ, JINGXU_JOB='{job}', JINGXU_SECONDS='{seconds}'),
    timeout={seconds + 10})
print('JX_EXIT', jx_process.returncode)
"""


def _active(client, name):
    listing = client("sessions", timeout=35)
    clean = re.sub(r"\x1b\[[0-9;]*m", "", listing)
    names = re.findall(r"^\[([^\]]+)\]\s+\S+\s*\|\s*Hardware:", clean, re.M)
    if name in names:
        return True
    if not names and re.search(
        r"^(?:\[colab\]\s*)?No active sessions(?: found on server)?\.?\s*$", clean, re.M
    ):
        return False
    require(names and "?" not in names, "有无法识别的运行时，请在账号里核对。", "cleanup_unknown")
    return False


def _cleanup(client, name, created):
    # Never target an unrecognized runtime or another session on the account.
    if not created and not _active(client, name):
        return "allocation_not_found"
    try:
        client("stop", "-s", name, timeout=120)
    except Error:
        if not _active(client, name):
            return "no_longer_listed"
        raise
    require(not _active(client, name), f"请核对 {name} 的释放状态。", "cleanup_unknown")
    return "released"


def _delivery_summary(state):
    report = state.get("report", {})
    if state.get("local") and state.get("download", {}).get("status") == "verified":
        return "film_verified"
    if state.get("download", {}).get("status") == "receiving":
        return "partial"
    if state.get("review"):
        return "stills_only" if state.get("review_mode") == "stills" else "review_only"
    if report.get("status") == "complete":
        return "drive_only"
    if report.get("status") == "paused":
        return "batch_saved" if report.get("new", 0) + report.get("reused", 0) > 0 else "paused_empty"
    return "unknown"


def run(
    manifest,
    plan,
    *,
    execute,
    allow_drive,
    accept_h3,
    max_cu,
    minutes=90,
    limit=None,
    cache=False,
    fetch=False,
    client=None,
    review_copy=True,
    local_mib=32,
    stills_only=False,
    confirm=None,
):
    request = preview(
        plan,
        max_cu=max_cu,
        minutes=minutes,
        limit=limit,
        cache=cache,
        fetch=fetch,
        review_copy=review_copy,
        stills_only=stills_only,
        local_mib=local_mib,
    )
    if not execute:
        return request
    require(
        allow_drive and accept_h3, "真实运行需要明确同意 Drive 挂载并确认 H3 授权。", "approval_required"
    )
    require(max_cu is not None, "必须明确指定本次 CU 上限。", "approval_required")
    if client is None:
        require(os.environ.get("JINGXU_OFFLINE") != "1", "当前离线锁已开启。", "offline")
    require(
        confirm and confirm == request["approval_id"],
        "制作单、预算或回传选项与确认编号不符。请先离线预览，重新核对。",
        "approval_mismatch",
    )
    if client is None:
        client = Official()
    base = project_dir(manifest, plan)
    root = under(base, "cloud")
    with exclusive(root), tempfile.TemporaryDirectory(prefix="jx-run-") as temp_name:
        path = under(root, "latest.json")
        last = read(path) if path.exists() else {}
        if last.get("released") is False:
            prev = last.get("job", "")
            require(
                isinstance(prev, str) and re.fullmatch(r"jx-[0-9a-f]{16}", prev), "前次任务记录异常。"
            )
            require(not _active(client, prev), f"先检查原任务 {prev}，避免重复开机。", "active_previous")
        tmp = Path(temp_name)
        name = "jx-" + uuid.uuid4().hex[:16]
        archive = tmp / (name + ".pyz")
        remote = f"/content/{name}"
        package(archive, manifest, plan, name, limit, cache)
        start = usage(client("usage", timeout=45))
        require(start["balance"] >= max_cu, "余额低于本次申请的 CU 上限，未开机。", "budget")
        state = {
            "job": name,
            "revision": plan["revision"],
            "version": VERSION,
            "status": "allocating",
            "session": "requesting",
            "released": False,
            "approval_id": confirm,
            "max_cu": max_cu,
            "minutes": minutes,
            "initial": start,
            "started": now(),
        }
        write(path, state)
        created = False
        try:
            begin = time.monotonic()
            client("new", "-s", name, "--gpu", "A100", "--high-mem", timeout=min(600, minutes * 60))
            created = True
            state["session"] = "allocated"
            running = usage(client("usage", timeout=45))
            meter = Budget(start, max_cu, minutes, begin)
            state.update(status="uploading", account=running, meter=meter.sample(running))
            write(path, state)
            client("drivemount", "-s", name, timeout=min(420, meter.left(90)))
            client("upload", "-s", name, archive, remote + ".pyz", timeout=min(240, meter.left(90)))
            if wants_pause(root, name):
                state.update(status="paused", pause_reason="user")
                return state
            snippet = tmp / "launch.py"
            snippet.write_text(launcher(name, file_digest(archive), meter.left(75)), encoding="utf-8")
            state.update(status="running")
            write(path, state)
            observer = Observer(client, name, root, tmp, meter, state, usage)
            report = observer.run(snippet)
            require(report.get("job") == name, "云端回执编号不匹配。", "bad_receipt")
            require(
                report.get("status") in ("complete", "paused"),
                f"云端未完成。{report.get('error', report.get('reason', '未返回结果'))}",
                "worker_error",
            )
            require(report["revision"] == plan["revision"], "云端回执版本不符。", "bad_receipt")
            state.update(status=report["status"], report=report)
            if report["status"] == "complete":
                state["message"] = "已收到云端成片回执，原件保存在 Drive。请另看回传和释放状态。"
            elif report.get("new", 0) + report.get("reused", 0):
                state["message"] = "已暂停。本批已验证的片段留在 Drive，下次可按制作单继续。"
            else:
                state["message"] = "已暂停，尚无新片段。请先核对剩余预算和运行环境。"
            write(path, state)
            deliver(
                client,
                tmp,
                root,
                meter,
                state,
                plan,
                fetch=fetch,
                preview=review_copy,
                stills_only=stills_only,
                local_mib=local_mib,
            )
        except BaseException as exc:
            state.update(
                status="unconfirmed" if not state.get("report") else "delivery_issue",
                reason=getattr(exc, "code", type(exc).__name__),
            )
            raise
        finally:
            try:
                state["session"] = _cleanup(client, name, created)
                state["released"] = True
            except (Exception, KeyboardInterrupt) as exc:
                state["session"] = "release_unconfirmed"
                state["cleanup"] = f"未确认显卡已释放。请立即在 Colab 检查 {name}。"
                raise Error(state["cleanup"], "cleanup_unknown") from exc
            finally:
                state["delivery"] = _delivery_summary(state)
                state["ended"] = now()
                write(path, state)
                write(under(root, name + ".json"), state)
                write(under(root, "states/" + plan["revision"] + ".json"), state)
        return state
