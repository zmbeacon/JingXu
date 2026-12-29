"""An auditable, local rehearsal of packaging, node routing, cutting and delivery.

The typed request and media staging are real. The stand-in renderer returns a marked,
silent slate. There is no account, network client, server or model in this path.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

from . import VERSION, cloud, media
from .comfy import H3
from .files import now, read, require, under, write
from .graph import files_for, validate_links
from .plan import project_dir
from .production import Cards, produce
from .slate import slate
from .worker import unpack_job


class Stage:
    """Inspect routing and all staged references without interpreting external code."""

    def __init__(self, temp, plan):
        self.input = temp / "input"
        self.input.mkdir()
        self.plan = plan
        self.size = Cards.sizes[plan["aspect"]]
        self.index = None
        self.last = None

    def execute(self, nodes, prefix):
        validate_links(nodes)
        current = self.plan["shots"][self.index - 1]
        require(
            nodes["condition"]["inputs"]["length"] == current["raw_frames"],
            "演练生成帧数与制作单不相符。",
            "routing_error",
        )
        require(
            nodes["save"]["inputs"]["video"] == ["combine", 0]
            and nodes["combine"]["inputs"]["audio"] == ["listen", 0],
            "音视频输出未完整连通。",
            "routing_error",
        )
        staged = []
        for node in nodes.values():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    require(
                        len(value) == 2 and value[0] in nodes and type(value[1]) is int,
                        "工作流存在未连接的输入。",
                        "routing_error",
                    )
            field = {"LoadImage": "image", "LoadVideo": "file", "LoadAudio": "audio"}.get(
                node["class_type"]
            )
            if field:
                path = under(self.input, node["inputs"][field])
                require(path.is_file() and path.stat().st_size > 0, "演练缺少参考素材。", "routing_error")
                staged.append({"type": node["class_type"], "bytes": path.stat().st_size})
        if current["join"] == "motion":
            require(
                nodes["guide"]["inputs"]["conditioning"] == ["carry", 0]
                and nodes["carry"]["inputs"]["latent"] == ["condition", 1],
                "动态参考未接入。",
                "routing_error",
            )
            movie = under(self.input, nodes["load_bridge"]["inputs"]["file"])
            require(
                media.probe(movie)["frames"] == current["guide_frames"],
                "动态参考长度不合。",
                "routing_error",
            )
        self.last = {
            "shot": current["id"],
            "prompt_checked": nodes["condition"]["inputs"]["prompt"] == current["prompt"],
            "node_types": sorted({n["class_type"] for n in nodes.values()}),
            "staged": staged,
            "steps": nodes["schedule"]["inputs"]["steps"],
            "raw_frames": current["raw_frames"],
            "guide_frames": current.get("guide_frames", 0),
            "guide_sound": current.get("guide_sound", False),
        }
        require(self.last["prompt_checked"], "演练提示与制作单不符。", "routing_error")
        dest = self.input / (prefix + ".mp4")
        slate(dest, self.size, self.index, current["raw_frames"], current["frames"])
        return dest


class OfflineProvider(H3):
    kind = "rehearsal"

    def __init__(self, plan, assets, engine):
        super().__init__(plan, assets, engine)
        self.size = engine.size

    def source(self, shot, index, previous, work):
        self.engine.index = index
        return super().source(shot, index, previous, work)

    def evidence(self):
        return self.engine.last


def rehearse(sheet, plan, *, limit=None, notify=None):
    """Do not even instantiate the official client. Use a disposable local package."""
    scope = cloud.preview(plan, limit=limit)
    root = project_dir(sheet, plan)
    root.mkdir(parents=True, exist_ok=True)
    temp_lock = os.environ.get("JINGXU_OFFLINE")
    os.environ["JINGXU_OFFLINE"] = "1"
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix="local-stage-") as directory:
            temp = Path(directory)
            assets = temp / "assets"
            assets.mkdir()
            job = "jx-" + uuid.uuid4().hex[:16]
            request = temp / "offline.pyz"
            cloud.package(request, sheet, plan, job, limit, False)
            unpacked, config = unpack_job(request, assets)
            require(unpacked == plan and config["job"] == job, "演练打包与解包内容不一致。", "bad_bundle")
            engine = Stage(temp, unpacked)
            provider = OfflineProvider(unpacked, assets, engine)
            state = produce(unpacked, root, provider, limit=limit, notify=notify, scratch=temp)
            local = under(root, "rehearsal")
            evidence = []
            for row in state["completed"]:
                receipt = read(under(local, f"shots/{row['id']}/{row['key']}.json"))
                detail = receipt.get("evidence", {})
                require(
                    detail.get("shot") == row["id"] and detail.get("prompt_checked"),
                    "缺少该片段的演练记录。",
                    "bad_receipt",
                )
                evidence.append(detail)
            details = {
                "tool": VERSION,
                "revision": plan["revision"],
                "created": now(),
                "status": state["status"],
                "contacted": False,
                "gpu": False,
                "model_generated": False,
                "weights_downloaded": 0,
                "package_bytes": request.stat().st_size,
                "reference_bytes": scope["reference_bytes"],
                "model_bytes_if_full": scope["weight_bytes"],
                "models_if_full": list(files_for(unpacked)),
                "tested": evidence,
                "notes": "本地离线校验。未请求服务端节点、未启动模型。影片为静音计时卡。",
            }
            path = under(local, f"checks/{plan['revision']}-{state['run'][:10]}.json")
            write(path, details)
            return {
                **state,
                "contacted": False,
                "model_generated": False,
                "evidence": str(path),
                "message": details["notes"],
            }
    finally:
        if temp_lock is None:
            os.environ.pop("JINGXU_OFFLINE", None)
        else:
            os.environ["JINGXU_OFFLINE"] = temp_lock
