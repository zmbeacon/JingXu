"""Motion, multimodal, timing and worker boundaries. All clips are synthetic fixtures."""

import copy
import wave
import zipfile
from unittest.mock import patch

from support import Workspace
from jx import continuity, cloud, graph, media, worker
from jx.comfy import H3
from jx.files import Error
from jx.plan import aligned, compile_plan, get_plan, split_lengths
from jx.production import produce
from jx.revisions import affected
from jx.slate import slate


class MotionTests(Workspace):
    def moving(self):
        movie = self.root / "海岸 # 参考.mp4"
        audio = self.root / "测试信号.wav"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=192x108:d=3:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=f=800:r=44100:d=3",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-crf",
            "16",
            "-c:a",
            "aac",
            movie,
        )
        media.ffmpeg("-f", "lavfi", "-i", "sine=f=443:r=44100:d=2.5", "-c:a", "pcm_s16le", audio)
        return movie, audio

    def test_motion_grid_every_second(self):
        for seconds in range(1, 1801):
            for guide in (5, 22, 39):
                total = seconds * 24
                lengths = continuity.anchor_lengths(
                    total,
                    split_lengths(total),
                    from_motion=False,
                    inside_motion=True,
                    overlap=guide,
                    chain=3,
                )
                if sum(lengths) != total or min(lengths) <= 0:
                    self.fail((seconds, guide, lengths))
                for i, n in enumerate(lengths):
                    start = guide if i % 3 != 0 else 0
                    if n > 360 or aligned(n + start) > 362:
                        self.fail((seconds, guide, i, n))
        # Exactly 15 seconds after a long guide must be divided to avoid a 399-frame job.
        self.spec.update(seconds=20)
        self.spec["scenes"][1].update(seconds=15, join="motion", inside="motion", guide_frames=39)
        shots = compile_plan(self.spec, self.root)["shots"]
        self.assertEqual(len(shots), 3)
        self.assertTrue(all(s["trim_in"] == 39 for s in shots[1:]))
        self.assertEqual(sum(s["frames"] for s in shots), 480)

    def test_reanchoring_and_cascades(self):
        self.spec["seconds"] = 60
        self.spec["scenes"] = [
            {
                "id": "walk",
                "seconds": 60,
                "prompt": "Lighthouse",
                "inside": "motion",
                "guide_frames": 22,
                "anchor": self.fake_png(),
            }
        ]
        plan = compile_plan(self.spec, self.root)
        shots = plan["shots"]
        self.assertEqual([s["join"] for s in shots], ["cut", "motion", "motion", "cut", "motion"])
        self.assertEqual(shots[3]["first"], self.spec["scenes"][0]["anchor"])
        self.assertEqual(
            affected(plan, ["walk-001"]), (["walk-002", "walk-003"], ["walk-004", "walk-005"])
        )
        for s in shots:
            self.assertEqual(s["frames"] + s["trim_in"] + s["trim_out"], s["raw_frames"])
        for frame_count in (1, 6, 21, 40, True):
            self.spec["scenes"][0]["guide_frames"] = frame_count
            with self.assertRaises(Error):
                compile_plan(self.spec, self.root)

    def test_reference_and_turbo_graph(self):
        movie, audio = self.moving()
        self.spec.update(turbo=True, windowed=True)
        sc = self.spec["scenes"][1]
        sc.update(
            join="motion",
            refs=[self.fake_png()],
            videos=[movie.name],
            audios=[audio.name],
            prompt="镜头跟随 <Picture 1>，参考 <Video 1> 和 <Audio 1>。",
        )
        self.save()
        plan = get_plan(self.doc)
        self.assertEqual(len(plan["files"]), 3)
        self.assertEqual(
            set(graph.files_for(plan)),
            {"image", "sound", "encoder", "fl", "ref", "turbo_ref", "turbo_fl"},
        )
        staged = {
            "ref0": "photo.png",
            "video0": "image.mp4",
            "audio0": "signal.wav",
            "bridge": "end.mp4",
            "bridge_audio": "end.wav",
        }
        nodes = graph.graph(plan["shots"][1], plan["canvas"], staged, "fixture")
        self.assertEqual(nodes["guide"]["inputs"]["conditioning"], ["carry", 0])
        self.assertEqual(nodes["carry"]["inputs"]["frame_idx"], 0)
        self.assertEqual(nodes["carry"]["inputs"]["audio"], ["load_bridge_audio", 0])
        self.assertEqual(nodes["carry"]["inputs"]["image"], ["frames_bridge", 0])
        self.assertEqual(nodes["load_bridge"]["inputs"]["file"], "end.mp4")
        self.assertEqual(nodes["condition"]["inputs"]["ref_videos.ref_video_0"], ["frames_video0", 0])
        self.assertEqual(nodes["condition"]["inputs"]["ref_audios.ref_audio_0"], ["load_audio0", 0])
        self.assertEqual(nodes["schedule"]["inputs"]["steps"], 4)
        self.assertEqual(nodes["window"]["inputs"]["model"], ["fast", 0])
        self.assertEqual(nodes["window"]["inputs"]["context_overlap"], 39)
        fl = graph.graph(plan["shots"][0], plan["canvas"], {}, "fixture2")
        self.assertEqual(fl["schedule"]["inputs"]["steps"], 8)
        self.assertNotIn("window", fl)
        self.assertNotEqual(nodes["fast"]["inputs"]["lora_name"], fl["fast"]["inputs"]["lora_name"])
        archive = self.root / "request.pyz"
        cloud.package(archive, self.doc, plan, "jx-" + "1" * 16, None, False)
        remote, settings = worker.unpack_job(archive, self.root / "portable")
        self.assertEqual(plan, remote)
        with zipfile.ZipFile(archive) as zipfile_in:
            self.assertEqual(sum(name.startswith("input/blobs/") for name in zipfile_in.namelist()), 3)
        sc.update(guide_sound=False)
        changed = compile_plan(self.spec, self.root)
        nodes = graph.graph(changed["shots"][1], plan["canvas"], staged, "fixture")
        self.assertNotIn("load_bridge_audio", nodes)
        self.assertNotEqual(plan["revision"], changed["revision"])

    def test_bounded_references(self):
        movie, audio = self.moving()
        ref = self.fake_png()
        for bad in [
            {"audios": [audio.name]},
            {"videos": [audio.name]},
            {"refs": [ref], "audios": [movie.name]},
            {"videos": [movie.name] * 4},
            {"videos": [movie.name] * 3, "refs": [ref] * 9, "audios": [audio.name]},
            {"videos": [movie.name], "prompt": "<Video 2>"},
            {"videos": [movie.name], "first": ref},
            {"videos": [movie.name], "inside": "continue"},
            {"audios": [audio.name], "refs": [ref], "prompt": "<Audio 0>"},
            {"videos": [movie.name], "source": movie.name},
        ]:
            spec = copy.deepcopy(self.spec)
            spec["scenes"][0].update(bad)
            with self.subTest(fields=bad), self.assertRaises(Error):
                compile_plan(spec, self.root)
        short = self.root / "short.wav"
        media.ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.5", short)
        with self.assertRaises(Error):
            continuity.inspect_reference(short, "audio")
        converted = continuity.convert_ref(movie, self.root, "video", 0)
        self.assertEqual(media.probe(converted)["frames"], 72)
        self.assertIsNone(media.probe(converted)["audio"])
        track = continuity.convert_ref(audio, self.root, "audio", 0)
        with wave.open(str(track), "rb") as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getnframes()), (32000, 2, 80000))

    def test_tail_frames_and_audio_are_the_accepted_last_samples(self):
        current = self.root / "previous.mov"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "nullsrc=s=96x64:d=6:r=24,geq=lum='N+16':cb=128:cr=128",
            "-f",
            "lavfi",
            "-i",
            "sine=f=441:r=48000:d=6",
            "-c:v",
            "libx264",
            "-crf",
            "0",
            "-threads",
            "1",
            "-ac",
            "2",
            "-c:a",
            "alac",
            current,
        )

        def luma(path):
            return media.ffmpeg(
                "-i",
                path,
                "-map",
                "0:v:0",
                "-vf",
                "extractplanes=y,crop=1:1",
                "-pix_fmt",
                "gray",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-",
            )

        original = media.ffmpeg("-i", current, "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "s16le", "-")
        for count in (5, 22, 39):
            movie, sound = continuity.tail_pair(current, 144, count, [96, 64], self.root)
            pix = luma(movie)
            self.assertEqual(len(pix), count)
            self.assertLessEqual(abs(pix[-1] - 159), 1)
            self.assertLessEqual(abs(pix[0] - (160 - count)), 1)
            with wave.open(str(sound), "rb") as w:
                self.assertEqual(
                    (w.getframerate(), w.getnchannels(), w.getnframes()), (48000, 2, count * 2000)
                )
                self.assertEqual(w.readframes(w.getnframes()), original[-count * 2000 * 4 :])
        for count, start, total in ((24, 1, 124), (48, 22, 124), (120, 22, 144)):
            dest = self.root / "edit.mov"
            media.normalize(
                current, dest, count, [96, 64], start=start, required_raw=total, keep_end=True
            )
            pix = luma(dest)
            self.assertEqual((len(pix), pix[0], pix[-1]), (count, 16 + start, 15 + total))
        _, empty = continuity.tail_pair(current, 144, 5, [96, 64], self.root, False)
        self.assertIsNone(empty)

    def test_only_declared_assets_are_staged(self):
        movie, audio = self.moving()
        sc = self.spec["scenes"][1]
        sc.update(join="motion", videos=[movie.name], audios=[audio.name], guide_frames=22)
        plan = compile_plan(self.spec, self.root)

        class Engine:
            def __init__(engine):
                engine.input = self.root / "input"
                engine.input.mkdir()
                engine.calls = 0

            def execute(engine, nodes, prefix):
                engine.calls += 1
                if engine.calls == 2:
                    self.assertEqual(nodes["carry"]["class_type"], "MiniMaxH3AddGuide")
                    for k, p in (
                        ("load_bridge", "file"),
                        ("load_video0", "file"),
                        ("load_audio0", "audio"),
                        ("load_bridge_audio", "audio"),
                    ):
                        self.assertTrue((engine.input / nodes[k]["inputs"][p]).is_file())
                count = nodes["condition"]["inputs"]["length"]
                dest = engine.input / (prefix + ".mp4")
                slate(dest, (320, 180), engine.calls, count, count)
                return dest

        engine = Engine()
        result = produce(plan, self.root, H3(plan, self.root, engine), scratch=self.root / "temp")
        self.assertEqual((result["new"], engine.calls, result["media"]["frames"]), (2, 2, 240))
        self.assertFalse(list(engine.input.iterdir()))
        user_file = engine.input / "untouched.txt"
        user_file.write_bytes(b"earlier")
        with patch("jx.comfy.graph", side_effect=Error("fixture abort")), self.assertRaises(Error):
            first = dict(plan["shots"][0], first=self.fake_png("sample.png"))
            H3(plan, self.root, engine).source(first, 1, None, self.root)
        self.assertEqual(list(engine.input.iterdir()), [user_file])
        self.assertEqual(user_file.read_bytes(), b"earlier")
