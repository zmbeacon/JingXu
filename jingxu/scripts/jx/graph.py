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
    "fl": ("diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
           20970379616, "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a"),
    "ref": ("diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
           20970379616, "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    "encoder": ("text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
           15687142551, "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6"),
    "sound": ("vae/minimax_h3_audio_vae_fp32.safetensors",
           605254808, "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    "image": ("vae/minimax_h3_video_vae_int8_convrot.safetensors",
           2811065184, "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
}


def files_for(plan):
    parts = {"encoder", "sound", "image"}
    parts.update("ref" if s["mode"] == "reference" else "fl" for s in plan["shots"])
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

    def image(role):
        file = filenames[role]
        require(re.fullmatch(r"[A-Za-z0-9_-]+[.](png|webp|jpg|jpeg)", file), "输入名称不安全。")
        return node("load_" + role, "LoadImage", image=file)

    ref = shot["mode"] == "reference"
    model = node("unet", "UNETLoader", unet_name=name("ref" if ref else "fl"), weight_dtype="default")
    clip = node("text", "CLIPLoader", clip_name=name("encoder"), type="minimax", device="default")
    vae = node("visual", "VAELoader", vae_name=name("image"))
    sound = node("acoustic", "VAELoader", vae_name=name("sound"))
    params = {"width": w, "height": h, "length": shot["raw_frames"],
              "clip": clip, "vae": vae, "prompt": shot["prompt"]}
    if ref:
        params.update(audio_vae=sound, ref_image_size="match")
        for i in range(len(shot["refs"])):
            params[f"ref_images.ref_image_{i}"] = image(f"ref{i}")
        positive = node("condition", "MiniMaxH3ReferenceToVideo", **params)
    else:
        if shot["first"] or shot["parent"]:
            params["first_frame"] = image("first")
        if shot["last"]:
            params["last_frame"] = image("last")
        positive = node("condition", "MiniMaxH3ImageToVideo", **params)
    noise = node("seed", "RandomNoise", noise_seed=shot["seed"])
    guide = node("guide", "BasicGuider", model=model, conditioning=positive)
    sampler = node("sampler", "KSamplerSelect", sampler_name="res_multistep")
    schedule = node("schedule", "BasicScheduler", model=model, scheduler="simple", steps=20, denoise=1.0)
    sampled = node("sample", "SamplerCustomAdvanced", noise=noise, guider=guide,
                   sampler=sampler, sigmas=schedule, latent_image=["condition", 1])
    frames = node("decode", "VAEDecode", samples=sampled, vae=vae)
    audio = node("listen", "VAEDecodeAudio", samples=sampled, vae=sound)
    video = node("combine", "CreateVideo", audio=audio, images=frames, fps=float(FPS))
    node("save", "SaveVideo", video=video, filename_prefix=prefix, format="mp4", **{"format.codec": "auto"})
    return g


def check_nodes(nodes, graph_data):
    required = {n["class_type"] for n in graph_data.values()}
    missing = required - set(nodes)
    if missing:
        raise Error("当前 ComfyUI 缺少节点 " + ", ".join(sorted(missing)), "node_mismatch")
    for item in graph_data.values():
        cls = item["class_type"]
        schema = nodes[cls].get("input", {}).get("required", {})
        for k, spec in schema.items():
            if k not in item["inputs"]:
                require(any(i.startswith(k + ".") for i in item["inputs"]),
                        f"节点参数缺失 {cls}.{k}", "node_mismatch")
            elif isinstance(spec, list) and spec and isinstance(spec[0], list) and spec[0]:
                require(item["inputs"][k] in spec[0], f"节点不接受当前设置 {cls}.{k}。", "node_mismatch")
