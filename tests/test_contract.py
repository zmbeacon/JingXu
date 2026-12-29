"""Static interface projection, not a captured network response or an installed server.

Port names checked against ComfyUI v0.50.0 at COMFY_REV in nodes.py and
comfy_extras/nodes_{minimax_h3,context_windows,video,audio,custom_sampler}.py.
Only the fields needed by JingXu are modeled. Optional names start with '?'.
"""

import copy
from pathlib import Path
from unittest.mock import patch

from support import Workspace
from test_cloud import FakeCLI
from jx import cloud, graph, media
from jx.comfy import Engine, PrivateAPI
from jx.continuity import validate_for_upload
from jx.files import Error
from jx.plan import get_plan
from jx.runtime import prepare_weights, setup

PORTS = {
    "UNETLoader": ("unet_name:COMBO weight_dtype:COMBO", "MODEL"),
    "CLIPLoader": ("clip_name:COMBO type:COMBO ?device:COMBO", "CLIP"),
    "VAELoader": ("vae_name:COMBO", "VAE"),
    "LoadImage": ("image:COMBO", "IMAGE MASK"),
    "LoadVideo": ("file:COMBO", "VIDEO"),
    "LoadAudio": ("audio:COMBO", "AUDIO"),
    "GetVideoComponents": ("video:VIDEO", "IMAGE AUDIO FLOAT COMBO COMBO"),
    "MiniMaxH3ImageToVideo": (
        "clip:CLIP vae:VAE prompt:STRING width:INT height:INT length:INT "
        "?first_frame:IMAGE ?last_frame:IMAGE",
        "CONDITIONING LATENT",
    ),
    "MiniMaxH3ReferenceToVideo": (
        "clip:CLIP ?vae:VAE ?audio_vae:VAE prompt:STRING width:INT height:INT length:INT "
        "ref_image_size:COMBO ?ref_images:AUTOGROW ?ref_videos:AUTOGROW "
        "?ref_audios:AUTOGROW ?ref_video_audios:AUTOGROW",
        "CONDITIONING LATENT",
    ),
    "MiniMaxH3AddGuide": (
        "positive:CONDITIONING ?vae:VAE ?audio_vae:VAE latent:LATENT "
        "?image:IMAGE ?audio:AUDIO frame_idx:INT",
        "CONDITIONING",
    ),
    "MiniMaxH3ContextWindows": (
        "model:MODEL context_length:INT context_overlap:INT fuse_method:COMBO "
        "freenoise:BOOLEAN split_conds_to_windows:BOOLEAN ?sequential_steps:INT "
        "?carry_frames:INT",
        "MODEL",
    ),
    "LoraLoaderModelOnly": ("model:MODEL lora_name:COMBO strength_model:FLOAT", "MODEL"),
    "RandomNoise": ("noise_seed:INT", "NOISE"),
    "BasicGuider": ("model:MODEL conditioning:CONDITIONING", "GUIDER"),
    "KSamplerSelect": ("sampler_name:COMBO", "SAMPLER"),
    "BasicScheduler": ("model:MODEL scheduler:COMBO steps:INT denoise:FLOAT", "SIGMAS"),
    "SamplerCustomAdvanced": (
        "noise:NOISE guider:GUIDER sampler:SAMPLER sigmas:SIGMAS latent_image:LATENT",
        "LATENT LATENT",
    ),
    "VAEDecode": ("samples:LATENT vae:VAE", "IMAGE"),
    "VAEDecodeAudio": ("samples:LATENT vae:VAE", "AUDIO"),
    "CreateVideo": (
        "images:IMAGE fps:FLOAT ?audio:AUDIO ?bit_depth:COMBO ?color_space:COMBO "
        "?chroma_subsampling:COMBO ?codec:COMBO",
        "VIDEO",
    ),
    "SaveVideo": (
        "video:VIDEO filename_prefix:STRING format:DYNAMIC_COMBO ?codec:DYNAMIC_COMBO",
        "VIDEO",
    ),
}


def catalog():
    result = {}
    for name, (ports, out) in PORTS.items():
        info = {"required": {}, "optional": {}}
        for field in ports.split():
            key, kind = field.lstrip("?").split(":")
            info["optional" if field.startswith("?") else "required"][key] = [kind]
        result[name] = {"input": info, "output": out.split()}
    result["CLIPLoader"]["input"]["required"]["type"] = [["minimax"]]
    result["BasicScheduler"]["input"]["required"]["steps"] = ["INT", {"min": 1, "max": 10000}]
    result["KSamplerSelect"]["input"]["required"]["sampler_name"] = [
        "COMBO",
        {"options": ["res_multistep"]},
    ]
    return result


class Workflow(Workspace):
    def test_relevant_public_node_ports(self):
        plan = get_plan(self.doc)
        seen = set()
        files = {
            "video0": "v0.mp4",
            "audio0": "a0.wav",
            "ref0": "sample.jpg",
            "bridge": "bridge.mp4",
            "bridge_audio": "bridge.wav",
            "first": "first.png",
            "last": "last.png",
        }
        for mode in ("text", "keyframes", "reference"):
            for boost in (False, True):
                for windows in (False, True):
                    actions = ("cut",) if mode == "text" else ("cut", "motion")
                    for join in actions:
                        shot = dict(
                            plan["shots"][0],
                            mode=mode,
                            turbo=boost,
                            windowed=windows,
                            raw_frames=311,
                            guide_sound=True,
                            join=join,
                            parent="a" if join == "motion" else None,
                        )
                        if mode == "keyframes":
                            shot.update(first=None if join == "motion" else "a.png", last="b.png")
                        if mode == "reference":
                            shot.update(videos=["v.mp4"], audios=["a.wav"], refs=["image.jpg"])
                        nodes = graph.graph(shot, plan["canvas"], files, "fixture")
                        graph.check_nodes(catalog(), nodes)
                        seen.update(n["class_type"] for n in nodes.values())
        self.assertEqual(seen, set(PORTS))

    def test_bad_port_index_edge_and_options_are_rejected(self):
        plan = get_plan(self.doc)
        request = graph.graph(plan["shots"][0], plan["canvas"], {}, "fixture")
        for node, key, value in [
            ("combine", "audio", ["decode", 0]),
            ("guide", "model", ["unet", 3]),
            ("guide", "conditioning", ["guide", 0]),
            ("visual", "unexpected", "foo"),
            ("schedule", "steps", 0),
            ("save", "video", ["not_present", 0]),
            ("sampler", "sampler_name", "no-sampler"),
        ]:
            candidate = copy.deepcopy(request)
            candidate[node]["inputs"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(Error) as problem:
                graph.check_nodes(catalog(), candidate)
            self.assertEqual(problem.exception.code, "node_mismatch")

    def test_wrong_prompt_token_is_not_polled(self):
        plan = get_plan(self.doc)
        request = graph.graph(plan["shots"][0], plan["canvas"], {}, "fixture")
        engine = Engine(self.root, Path("none"), self.root, 10**10)
        engine.catalog = catalog()

        class Wrong:
            calls = []

            def request(self, path, *args, **kwargs):
                self.calls.append(path)
                return {"prompt_id": "another-job"}

        engine.api = Wrong()
        with self.assertRaises(Error):
            engine.execute(request, "fixture")
        self.assertEqual(engine.api.calls, ["/prompt"])

    def test_all_live_entrances_honor_offline_lock(self):
        with patch("jx.comfy.free_port", side_effect=AssertionError("opening port")):
            for fn in (
                lambda: Engine(self.root, Path("none"), self.root, 10**10).__enter__(),
                lambda: PrivateAPI(8199).request("/system_stats"),
                cloud.Official,
                lambda: setup(self.root, 10**10),
                lambda: prepare_weights({}, self.root, None, 10**10, None),
            ):
                with self.assertRaises(Error) as problem:
                    fn()
                self.assertEqual(problem.exception.code, "offline")

    def test_truncated_image_fails_before_usage(self):
        image = self.fake_png("truncated.png")
        (self.root / image).write_bytes((self.root / image).read_bytes()[:14])
        self.spec["scenes"][0]["first"] = image
        self.save()
        p = get_plan(self.doc)
        fake = FakeCLI()
        with self.assertRaises(Error) as problem:
            cloud.run(
                self.doc,
                p,
                execute=True,
                allow_drive=True,
                accept_h3=True,
                max_cu=5,
                client=fake,
                confirm=cloud.preview(p, max_cu=5)["approval_id"],
            )
        self.assertEqual(problem.exception.code, "bad_reference")
        self.assertFalse(fake.steps)

    def test_reference_kind_cannot_change(self):
        ref = self.root / "v.mp4"
        media.ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=s=160x90:d=3:r=24", "-c:v", "libx264", "-threads", "1", ref
        )
        validate_for_upload(ref, "video")
        self.spec["scenes"][0]["videos"] = [ref.name]
        self.spec["scenes"][1].update(join="cut", first=ref.name)
        self.save()
        with self.assertRaises(Error):
            get_plan(self.doc)
