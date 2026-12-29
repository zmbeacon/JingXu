import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from support import Workspace, CLI, EXAMPLE
from jx import media
from jx.comfy import H3
from jx.files import Error, file_digest
from jx.plan import get_plan
from jx.production import Cards, Clips, produce, latest
from jx.slate import slate


class ShellTests(Workspace):
    def tool(self, *argv, success=0):
        r = subprocess.run(
            [sys.executable, "-B", str(CLI), *argv],
            capture_output=True,
            encoding="utf8",
            timeout=60,
            env={**os.environ, "JINGXU_OFFLINE": "1"},
        )
        self.assertEqual(r.returncode, success, r.stderr[-1600:])
        return json.loads(r.stdout if not success else r.stderr)

    def test_doctor(self):
        data = self.tool("doctor")
        self.assertTrue(data["offline_lock"])
        self.assertFalse(data["cloud_checked"])

    def test_safe_workflow(self):
        folder = self.root / "下雨了"
        target = self.tool("init", str(folder))["created"]
        self.tool("init", str(folder), success=2)
        result = self.tool("plan", target, "--save")
        self.assertTrue(Path(result["plan_path"]).is_file())
        self.assertEqual(result["frames"], 1440)
        self.assertEqual(self.tool("cloud", target)["contacted"], False)
        self.assertEqual(
            self.tool(
                "cloud", target, "--execute", "--allow-drive", "--accept-h3", "--max-cu", "7", success=2
            )["error"],
            "offline",
        )
        self.assertEqual(self.tool("status", target)["status"], "empty")


class MediaTests(Workspace):
    def test_01_minute_resume_and_verify(self):
        plan = get_plan(EXAMPLE)
        for limit, new, reused, status in [
            (2, 2, 0, "paused"),
            (None, 3, 2, "complete"),
            (None, 0, 5, "complete"),
        ]:
            state = produce(plan, self.root, Cards(plan), limit=limit)
            self.assertEqual((state["new"], state["reused"], state["status"]), (new, reused, status))
        stats = media.verify(Path(state["output"]), 1440, [640, 360], decode=True)
        self.assertEqual(stats["seconds"], 60)
        srt = Path(state["subtitles"]).read_text(encoding="utf8")
        self.assertIn("00:01:00,000", srt)
        self.assertIn("灯又亮了", srt)
        self.assertEqual(state["sha256"], file_digest(state["output"]))
        self.assertEqual(latest(self.root / "demo"), state)

    def test_corrupt_and_recover(self):
        plan = get_plan(self.doc)
        state = produce(plan, self.root, Cards(plan))
        first, second = state["completed"]
        receipt = self.root / "demo" / second["file"]
        receipt.write_bytes(b"truncated")
        repaired = produce(plan, self.root, Cards(plan))
        self.assertEqual((repaired["new"], repaired["reused"]), (1, 1))
        self.assertEqual(first, repaired["completed"][0])
        self.assertNotEqual(second["file"], repaired["completed"][1]["file"])
        self.assertTrue(Path(state["output"]).exists())

    def test_subtitle_change(self):
        plan = get_plan(self.doc)
        first = produce(plan, self.root, Cards(plan))
        self.spec["scenes"][0]["subtitle"] = "另一句字幕"
        self.save()
        second = produce(get_plan(self.doc), self.root, Cards(plan))
        self.assertEqual(first["output"], second["output"])
        self.assertNotEqual(first["subtitles"], second["subtitles"])
        self.assertEqual(second["new"], 0)

    def test_silent_import_different_fps(self):
        clips = self.root / "input"
        clips.mkdir()
        n = clips / "door-001.mp4"
        media.ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=s=192x108:r=30:d=5", "-c:v", "libx264", "-threads", "1", n
        )
        plan = get_plan(self.doc)
        with self.assertRaises(Error):
            Clips(plan, clips)
        shutil.copyfile(n, clips / "enter-001.mp4")
        state = produce(plan, self.root, Clips(plan, clips))
        self.assertEqual(state["kind"], "import")
        self.assertEqual(state["media"]["frames"], 240)
        self.assertEqual(state["media"]["audio_seconds"], 10)
        self.assertEqual(state["media"]["width"], 864)
        self.assertEqual(state["media"]["height"], 486)

    def test_reject_short_source(self):
        src = self.root / "raw.mp4"
        slate(src, (320, 180), 2, 24, 24)
        with self.assertRaises(Error):
            media.normalize(src, self.root / "clip.mov", 240, (320, 180))

    def test_offline_stub_engine(self):
        plan = get_plan(self.doc)

        class StandIn:
            def __init__(self, r):
                self.input = r / "engine_in"
                self.input.mkdir()
                self.seen = []

            def execute(self, graph, prefix):
                if self.seen:
                    image = graph["load_first"]["inputs"]["image"]
                    assert (self.input / image).is_file()
                self.seen.append(graph)
                n = graph["condition"]["inputs"]["length"]
                raw = self.input / (prefix + ".mp4")
                slate(raw, (320, 180), len(self.seen), n, n)
                return raw

        engine = StandIn(self.root)
        result = produce(plan, self.root, H3(plan, self.root, engine), scratch=self.root / "temp")
        self.assertEqual(len(engine.seen), 2)
        self.assertEqual(result["media"]["frames"], 240)
        self.assertEqual(result["media"]["sample_rate"], 48000)

    def test_trim_keyframe_pair(self):
        n = self.root / "keyed.mp4"
        slate(n, (320, 180), 1, 124, 120)
        stats = media.normalize(
            n, self.root / "edited.mov", 120, (320, 180), start=1, required_raw=124, keep_end=True
        )
        self.assertEqual(stats["frames"], 120)

    def test_short_fractional_edits(self):
        lengths = [31, 37, 121, 222, 359]
        src = self.root / "long.mp4"
        slate(src, (320, 180), 3, 362, 359)
        paths = [self.root / f"{i}.mov" for i in lengths]
        for n, dst in zip(lengths, paths):
            media.normalize(src, dst, n, (320, 180))
        stats = media.assemble(paths, lengths, self.root / "whole.mp4", (320, 180))
        self.assertEqual(stats["frames"], sum(lengths))
        self.assertLess(abs(stats["audio_seconds"] - sum(lengths) / 24), 1 / 24)
