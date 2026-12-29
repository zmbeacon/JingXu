"""Original H3 API graph based on ComfyUI's documented v0.50.0 core node signatures."""

from __future__ import annotations

import re
from pathlib import Path

from . import FPS
from .files import Error, require

COMFY_REV = "908b255d84823bcd8449ce149bdd1ef3706a6490"
MODEL_REPO = "Comfy-Org/MiniMax-H3"
MODEL_REV = "7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e"
WEIGHTS = {
    "turbo_fl": (
        "loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
        1956193000,
        "2339acdf19bfe123f46b971ea35d367a84adb85de43627e1eceafa5a5b2b111e",
    ),
    "turbo_ref": (
        "loras/minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
        1956193000,
        "5b9ab5ade15d0775676d01a907268a69a1468dc6033b3b0d3ded5502f3ebb84c",
    ),
    "fl": (
        "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        20970379616,
        "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a",
    ),
    "ref": (
        "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        20970379616,
        "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779",
    ),
    "encoder": (
        "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        15687142551,
        "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6",
    ),
    "sound": (
        "vae/minimax_h3_audio_vae_fp32.safetensors",
        605254808,
        "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48",
    ),
    "image": (
        "vae/minimax_h3_video_vae_int8_convrot.safetensors",
        2811065184,
        "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e",
    ),
}


def files_for(plan):
    parts = {"encoder", "sound", "image"}
    parts.update("ref" if s["mode"] == "reference" else "fl" for s in plan["shots"])
    parts.update(
        "turbo_ref" if s["mode"] == "reference" else "turbo_fl" for s in plan["shots"] if s.get("turbo")
    )
    return {key: WEIGHTS[key] for key in sorted(parts)}


def name(key):
    return Path(WEIGHTS[key][0]).name


def graph(shot, canvas, filenames, prefix):
    """The only external strings used here are media basenames and prompt text."""
    require(re.fullmatch(r"[a-z0-9_]+", prefix), "输出名称不安全。")
    w, h = canvas
    g = {}

    def node(key, cls, **inputs):
        g[key] = {"class_type": cls, "inputs": inputs}
        return [key, 0]

    def checked_name(role, extensions):
        file = filenames[role]
        require(re.fullmatch(r"[A-Za-z0-9_-]+[.](" + extensions + ")", file), "输入名称不安全。")
        return file

    def image(role):
        return node("load_" + role, "LoadImage", image=checked_name(role, "png|webp|jpg|jpeg"))

    def video_frames(role):
        movie = node("load_" + role, "LoadVideo", file=checked_name(role, "mp4"))
        return node("frames_" + role, "GetVideoComponents", video=movie)

    def sound_file(role):
        return node("load_" + role, "LoadAudio", audio=checked_name(role, "wav"))

    ref = shot["mode"] == "reference"
    model = node("unet", "UNETLoader", unet_name=name("ref" if ref else "fl"), weight_dtype="default")
    steps = 20
    if shot.get("turbo"):
        steps = 4 if ref else 8
        model = node(
            "fast",
            "LoraLoaderModelOnly",
            model=model,
            lora_name=name("turbo_ref" if ref else "turbo_fl"),
            strength_model=1.0,
        )
    if shot.get("windowed") and shot["raw_frames"] > 124:
        model = node(
            "window",
            "MiniMaxH3ContextWindows",
            model=model,
            context_length=124,
            context_overlap=39,
            fuse_method="pyramid",
            freenoise=True,
            split_conds_to_windows=False,
            sequential_steps=0,
            carry_frames=5,
        )
    clip = node("text", "CLIPLoader", clip_name=name("encoder"), type="minimax", device="default")
    vae = node("visual", "VAELoader", vae_name=name("image"))
    sound = node("acoustic", "VAELoader", vae_name=name("sound"))
    params = {
        "width": w,
        "height": h,
        "length": shot["raw_frames"],
        "clip": clip,
        "vae": vae,
        "prompt": shot["prompt"],
    }
    if ref:
        params.update(audio_vae=sound, ref_image_size="match")
        for i in range(len(shot["refs"])):
            params[f"ref_images.ref_image_{i}"] = image(f"ref{i}")
        for i in range(len(shot.get("videos", []))):
            params[f"ref_videos.ref_video_{i}"] = video_frames(f"video{i}")
        for i in range(len(shot.get("audios", []))):
            params[f"ref_audios.ref_audio_{i}"] = sound_file(f"audio{i}")
        positive = node("condition", "MiniMaxH3ReferenceToVideo", **params)
    else:
        if shot["first"] or (shot["parent"] and shot["join"] != "motion"):
            params["first_frame"] = image("first")
        if shot["last"]:
            params["last_frame"] = image("last")
        positive = node("condition", "MiniMaxH3ImageToVideo", **params)
    if shot["join"] == "motion":
        guide_args = {
            "positive": positive,
            "vae": vae,
            "latent": ["condition", 1],
            "frame_idx": 0,
            "image": video_frames("bridge"),
        }
        if shot["guide_sound"]:
            guide_args.update(audio_vae=sound, audio=sound_file("bridge_audio"))
        positive = node("carry", "MiniMaxH3AddGuide", **guide_args)
    noise = node("seed", "RandomNoise", noise_seed=shot["seed"])
    guide = node("guide", "BasicGuider", model=model, conditioning=positive)
    sampler = node("sampler", "KSamplerSelect", sampler_name="res_multistep")
    schedule = node(
        "schedule", "BasicScheduler", model=model, scheduler="simple", steps=steps, denoise=1.0
    )
    sampled = node(
        "sample",
        "SamplerCustomAdvanced",
        noise=noise,
        guider=guide,
        sampler=sampler,
        sigmas=schedule,
        latent_image=["condition", 1],
    )
    frames = node("decode", "VAEDecode", samples=sampled, vae=vae)
    audio = node("listen", "VAEDecodeAudio", samples=sampled, vae=sound)
    video = node("combine", "CreateVideo", audio=audio, images=frames, fps=float(FPS))
    node(
        "save", "SaveVideo", video=video, filename_prefix=prefix, format="mp4", **{"format.codec": "auto"}
    )
    return g


def validate_links(graph_data, nodes=None):
    """Check all routes, not just their names. Dynamic input groups carry typed subports."""
    require(
        isinstance(graph_data, dict) and "save" in graph_data,
        "工作流必须包含视频保存出口。",
        "node_mismatch",
    )
    visited, active = set(), set()

    def visit(name):
        require(name in graph_data and name not in active, "节点存在悬空连接或循环。", "node_mismatch")
        if name in visited:
            return
        active.add(name)
        current = graph_data[name]
        for field, link in current["inputs"].items():
            if not isinstance(link, list):
                continue
            require(
                len(link) == 2
                and isinstance(link[0], str)
                and type(link[1]) is int
                and 0 <= link[1] < 128,
                "工作流连接编号无效。",
                "node_mismatch",
            )
            src, index = link
            visit(src)
            if nodes:
                source_cls = graph_data[src]["class_type"]
                outputs = nodes[source_cls].get("output")
                if isinstance(outputs, list):
                    require(
                        index < len(outputs),
                        f"当前节点缺少输出端口 {source_cls}[{index}]。",
                        "node_mismatch",
                    )
                    schema = nodes[current["class_type"]].get("input", {})
                    target = schema.get("required", {}).get(field, schema.get("optional", {}).get(field))
                    expect = target[0] if isinstance(target, list) and target else None
                    if isinstance(expect, str) and expect in {
                        "MODEL",
                        "VAE",
                        "CLIP",
                        "IMAGE",
                        "AUDIO",
                        "VIDEO",
                        "CONDITIONING",
                        "LATENT",
                        "NOISE",
                        "GUIDER",
                        "SAMPLER",
                        "SIGMAS",
                    }:
                        require(
                            outputs[index] in (expect, "*"),
                            f"节点连接类型不符 {source_cls} → {field}。",
                            "node_mismatch",
                        )
        active.remove(name)
        visited.add(name)

    visit("save")
    require(visited == set(graph_data), "工作流存在未连接到成片的节点。", "node_mismatch")


def check_nodes(nodes, graph_data):
    require(isinstance(nodes, dict), "生成服务的节点目录不可用。", "node_mismatch")
    required = {n["class_type"] for n in graph_data.values()}
    missing = required - set(nodes)
    if missing:
        raise Error("当前 ComfyUI 缺少节点 " + ", ".join(sorted(missing)), "node_mismatch")
    require(all(isinstance(nodes[n], dict) for n in required), "节点目录格式异常。", "node_mismatch")
    validate_links(graph_data, nodes)
    for item in graph_data.values():
        cls = item["class_type"]
        schema = nodes[cls].get("input", {})
        required_keys = schema.get("required", {})
        keys = {**schema.get("optional", {}), **required_keys}
        for key in required_keys:
            require(
                key in item["inputs"] or any(i.startswith(key + ".") for i in item["inputs"]),
                f"节点参数缺失 {cls}.{key}",
                "node_mismatch",
            )
        for key, value in item["inputs"].items():
            root = key.split(".", 1)[0]
            if keys:
                require(key in keys or root in keys, f"当前节点不接受输入 {cls}.{key}。", "node_mismatch")
            spec = keys.get(key)
            if not isinstance(spec, list) or not spec or isinstance(value, list):
                continue
            # Files are staged only after startup, so the loader list may be older than its directory.
            if cls in {"LoadImage", "LoadAudio", "LoadVideo"}:
                continue
            opts = spec[1] if len(spec) >= 2 and isinstance(spec[1], dict) else {}
            choices = (
                spec[0]
                if isinstance(spec[0], list)
                else opts.get("options")
                if spec[0] == "COMBO"
                else None
            )
            if isinstance(choices, list) and all(isinstance(v, (str, int, float, bool)) for v in choices):
                require(value in choices, f"当前节点不接受设置 {cls}.{key}。", "node_mismatch")
            if spec[0] in ("INT", "FLOAT") and type(value) in (int, float):
                require(
                    opts.get("min", -float("inf")) <= value <= opts.get("max", float("inf")),
                    f"参数超出节点范围 {cls}.{key}。",
                    "node_mismatch",
                )
