"""Local-only integration test that runs the packaged worker using zipimport.

The worker runs without a developer checkout on PYTHONPATH.
The stand-in is a marked timing card, never a loaded or fake identifying model.
"""

from __future__ import annotations
import argparse
import os
import subprocess
import json
import sys
import tempfile
import shutil
from pathlib import Path
import zipfile
import uuid
import pkgutil
from unittest.mock import patch

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT / "tools"))
from offline_guard import offline_audit

sys.path.pop(0)


def emulated(archive, scratch):
    # Import only after using -I and prepending the generated zip application.
    sys.path.insert(0, str(archive))
    from jx import worker, VERSION
    from jx.files import read, write, require, file_digest
    from jx.graph import validate_links
    from jx.slate import slate

    require(isinstance(worker.__loader__, __import__("zipimport").zipimporter), "必须从作业包加载代码。")
    require(pkgutil.get_data("jx", "review_page.html"), "缺少审片页模板。")
    with zipfile.ZipFile(archive) as bundle:
        cfg = json.loads(bundle.read("input/settings.json"))
    require(archive.stem == cfg["job"], "作业名不符。")
    name = cfg["job"]
    info = {
        "renderer_calls": 0,
        "guide_frames": [],
        "weight_preparations": 0,
        "environment_preparations": 0,
    }

    class OfflineEngine:
        def __init__(self, checkout, py, temp, until):
            self.input = temp / "input"
            self.input.mkdir(exist_ok=True)

        def __enter__(self):
            return self

        def __exit__(self, *unused):
            return False

        def execute(self, nodes, prefix):
            from jx import media

            validate_links(nodes)
            info["renderer_calls"] += 1
            if "carry" in nodes:
                guide = self.input / nodes["load_bridge"]["inputs"]["file"]
                sound = self.input / nodes["load_bridge_audio"]["inputs"]["audio"]
                require(guide.is_file() and sound.is_file(), "接续素材不全。")
                info["guide_frames"].append(media.probe(guide)["frames"])
            count = nodes["condition"]["inputs"]["length"]
            target = self.input / (prefix + ".mp4")
            slate(target, (320, 180), info["renderer_calls"], count, 12 * 24)
            return target

    def mock_setup(temp, until):
        info["environment_preparations"] += 1
        return temp, Path(sys.executable)

    def mock_weights(*args, **opts):
        info["weight_preparations"] += 1

    with (
        patch.object(worker.os.path, "ismount", side_effect=lambda p: Path(p) == scratch / "drive"),
        patch.object(worker, "inspect_vm", return_value={"gpu": "OFFLINE_SIMULATOR"}),
        patch.object(worker, "setup", mock_setup),
        patch.object(worker, "prepare_weights", mock_weights),
        patch.object(worker, "Engine", OfflineEngine),
    ):
        code = worker._execute(scratch, archive, name, 600)
    state = read(scratch / (name + ".json"))
    require(
        not code and state["status"] in ("paused", "complete"),
        f"隔离子进程失败 {state.get('reason', '')} {state.get('error', '')}",
    )
    screen = state["screening"]
    index = Path(screen["index"])
    require(
        index.is_file() and "__JINGXU_DATA__" not in index.read_text(encoding="utf-8"), "审片页未填充。"
    )
    require(file_digest(screen["video"]) == screen["sha256"], "预览视频不完整。")
    info.update(
        runtime=VERSION,
        loaded_from_archive=True,
        isolated=bool(sys.flags.isolated),
        status=state["status"],
        ready=screen["ready"],
        new=state["new"],
        reused=state["reused"],
        verified_review=True,
        revision=state["revision"],
    )
    if state["status"] == "complete":
        path = Path(state["output"])
        require(file_digest(path) == state["sha256"], "临时成片校验不符。")
        info["output_sha256"] = state["sha256"]
        info["frames"] = state["media"]["frames"]
    write(scratch / (name + "-checked.json"), info)


def run(report):
    sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))
    from jx import cloud, VERSION
    from jx.files import now, read, write, require
    from jx.plan import get_plan

    report = report.absolute()
    require(report.suffix == ".json" and not report.exists(), "请指定新的 JSON 验收记录。")
    report.parent.mkdir(parents=True, exist_ok=True)
    trials = []
    receipt = {
        "version": VERSION,
        "started": now(),
        "contacted": False,
        "model_generated": False,
        "purpose": "在三个隔离的本机子进程里直接从作业包导入执行代码。模拟挂载、硬件及模型均由本地替身提供。保留真实剪辑、接续和审片校验。",
    }
    with tempfile.TemporaryDirectory(prefix="jx-worker 临时 # ", dir=report.parent) as tmp:
        base = Path(tmp)
        drive = base / "drive" / "MyDrive"
        drive.mkdir(parents=True)
        manifest = base / "project.json"
        shutil.copyfile(ROOT / "jingxu" / "assets" / "motion.json", manifest)
        plan = get_plan(manifest)
        for i, limit in enumerate((2, None, None)):
            name = "jx-" + uuid.uuid4().hex[:16]
            archive = base / (name + ".pyz")
            cloud.package(archive, manifest, plan, name, limit, False)
            with zipfile.ZipFile(archive) as packed:
                require(packed.testzip() is None, "作业包损坏。")
            p = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", Path(__file__).resolve(), "--child", archive],
                cwd=base,
                encoding="utf8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=300,
            )
            require(p.returncode == 0, f"临时隔离进程退出 {p.returncode} {p.stderr[-1000:]}")
            item = read(base / (name + "-checked.json"))
            require(
                item["isolated"] and item["loaded_from_archive"] and item["revision"] == plan["revision"],
                "实际载入的作业包与制作单不符。",
            )
            expected = ((2, 0, 2), (3, 2, 5), (0, 5, 5))[i]
            require((item["new"], item["reused"], item["ready"]) == expected, "恢复与预期不符。")
            require(item["renderer_calls"] == expected[0], "有多余的渲染请求。")
            require(item["guide_frames"] == ([22], [22, 22], [])[i], "动态参考数量不符。")
            if i == 2:
                require(
                    item["environment_preparations"] == item["weight_preparations"] == 0,
                    "已保存的完整批次不应重新准备环境。",
                )
                require(item["output_sha256"] == trials[1]["output_sha256"], "复用后成片改变。")
            trials.append(item)
            print(f"Offline worker {i + 1} verified", item, flush=True)
    receipt.update(passes=trials, finished=now(), status="passed", test_files_removed=True)
    write(report, receipt)


if __name__ == "__main__":
    sys.addaudithook(offline_audit)
    parser = argparse.ArgumentParser(description="隔离测试已打包的本机制作作业，不访问真实服务。")
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--report", type=Path)
    options.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        current = Path.cwd().resolve()
        if (
            not sys.flags.isolated
            or args.child.resolve().parent != current
            or not current.name.startswith("jx-worker ")
        ):
            raise RuntimeError("只允许在本次临时目录调用内部测试。")
        emulated(args.child.resolve(), current)
    else:
        run(args.report)
