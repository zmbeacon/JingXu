"""User workflows for alternate local takes and a completely offline graph rehearsal."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from support import Workspace, CLI, SKILL
from jx import cloud, media
from jx.files import Error, file_digest, read
from jx.plan import get_plan, compile_plan, project_dir, suggestions
from jx.production import Clips, produce
from jx.rehearsal import rehearse
from jx.revisions import recut


class PreviewTests(Workspace):
    def call(self, *args):
        r = subprocess.run(
            [sys.executable, "-B", CLI, *args],
            text=True,
            encoding="utf8",
            capture_output=True,
            env={**os.environ, "JINGXU_OFFLINE": "1"},
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        return json.loads(r.stdout)

    def test_motion_beats_and_dry_run(self):
        folder = self.root / "offline story"
        manifest = self.call("init", folder, "--template", "motion")["created"]
        plan = get_plan(manifest)
        self.assertEqual(plan["shots"][2]["start"], 576)
        self.assertEqual(len(set(s["prompt"] for s in plan["shots"])), 5)
        self.assertEqual(suggestions(plan), [])
        self.assertEqual(sum(s.get("guide_frames", 0) for s in plan["shots"]), 66)
        self.assertEqual(sum(s["raw_frames"] for s in plan["shots"]), 1521)
        preview = self.call("cloud", manifest, "--max-cu", "2", "--limit", "1")
        self.assertFalse(preview["contacted"])
        self.assertEqual(len(preview["approval_id"]), 24)
        self.assertFalse((folder / ".jingxu").exists())
        with patch.object(cloud, "Official", side_effect=AssertionError("must not initialize client")):
            first = rehearse(manifest, plan, limit=2)
            detail = read(first["evidence"])
            self.assertEqual(
                (first["status"], first["new"], first["screening"]["frames"]), ("paused", 2, 576)
            )
            self.assertFalse(detail["model_generated"])
            self.assertIn("MiniMaxH3AddGuide", detail["tested"][1]["node_types"])
            self.assertEqual(detail["tested"][1]["guide_frames"], 22)
            self.assertTrue(detail["tested"][1]["guide_sound"])
            self.assertEqual(detail["weights_downloaded"], 0)
        final = self.call("rehearse", manifest)
        self.assertEqual((final["new"], final["reused"]), (3, 2))
        self.assertEqual(media.verify(final["output"], 1440)["frames"], 1440)
        self.assertEqual(len(read(final["evidence"])["tested"]), 5)
        self.assertFalse(final["contacted"])
        self.assertTrue(Path(final["output"]).name.startswith("OFFLINE-TEST-"))
        self.assertFalse((project_dir(manifest, plan) / "cloud").exists())
        self.assertFalse(list(folder.rglob("*.pyz")))
        self.assertEqual(self.call("status", manifest, "--kind", "rehearsal")["status"], "complete")

    def test_beats_count_tags_and_identity(self):
        data = read(SKILL / "assets" / "motion.json")
        start = compile_plan(data, self.root)
        sc = data["scenes"][0]
        sc["beats"][1] = "第二段做水平移动。"
        changed = compile_plan(data, self.root)
        self.assertNotEqual(start["revision"], changed["revision"])
        self.assertEqual(start["shots"][0], changed["shots"][0])
        self.assertNotEqual(start["shots"][1], changed["shots"][1])
        for value in (["one"], ["  ", "yes"], ["<Picture 1>", "two"], "two", None):
            sc["beats"] = value
            with self.assertRaises(Error):
                compile_plan(data, self.root)
        del sc["beats"]
        self.assertEqual(len(suggestions(compile_plan(data, self.root))), 1)

    def clip_setup(self):
        self.spec.update(
            seconds=24,
            scenes=[
                {
                    "id": "coast",
                    "seconds": 24,
                    "prompt": "coast",
                    "source": "base.mp4",
                    "cues": [{"start": 11, "end": 13, "text": "跨切点字幕"}],
                }
            ],
        )
        self.save()
        for name, color, duration in (("base", "blue", 24), ("alt", "red", 14)):
            media.ffmpeg(
                "-f",
                "lavfi",
                "-i",
                f"color={color}:size=96x54:rate=24:duration={duration}",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=cl=stereo:r=48000:d={duration}",
                "-threads",
                "1",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                self.root / (name + ".mp4"),
            )

    def test_only_one_portion_replaced_and_restored(self):
        self.clip_setup()
        original = file_digest(self.doc)
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        first = produce(plan, base, Clips(plan, base=self.root))
        args = [self.doc, "--shot", "coast-002", "--source", "alt.mp4", "--source-in", "1"]
        dry = self.call("recut", *args)
        self.assertFalse(dry["changed"])
        self.assertEqual(dry["preserved"], ["coast-001"])
        self.assertEqual(dry["before"]["source_in"], 12)
        self.assertFalse(list(self.root.glob("cut-*.json")))
        saved = self.call("recut", *args, "--write")
        self.assertEqual(saved["to"], dry["to"])
        new = get_plan(saved["manifest"])
        self.assertEqual(new["subtitles"], plan["subtitles"])
        second = self.call("edit", saved["manifest"])
        self.assertEqual((second["new"], second["reused"]), (1, 1))
        self.assertEqual(second["completed"][0], first["completed"][0])
        self.assertNotEqual(second["output"], first["output"])
        self.assertEqual(media.verify(second["output"], 576)["seconds"], 24.0)
        self.assertEqual(file_digest(self.doc), original)
        self.assertEqual(file_digest(first["output"]), first["sha256"])
        reverted = recut(saved["manifest"], "coast-002", clear=True, write_changes=True)
        self.assertEqual(get_plan(reverted["manifest"]), plan)
        third = self.call("edit", reverted["manifest"])
        self.assertEqual(third["new"], 0)
        self.assertEqual(third["sha256"], first["sha256"])

    def test_stale_source_too_short_or_escape(self):
        self.clip_setup()
        for name, offset in (("alt.mp4", 3), ("../alt.mp4", 0), ("alt.mp4", 0.01)):
            with self.assertRaises(Error):
                recut(self.doc, "coast-002", source=name, source_in=offset, write_changes=True)
        self.assertFalse(list(self.root.glob("cut-*.json")))
        saved = recut(self.doc, "coast-002", source="alt.mp4", write_changes=True)
        with (self.root / "base.mp4").open("ab") as src:
            src.write(b"changed input")
        with self.assertRaises(Error) as problem:
            get_plan(saved["manifest"])
        self.assertEqual(problem.exception.code, "stale_recut")
