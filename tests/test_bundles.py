"""Portable directories contain only the selected playback material and derived metadata."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from support import Workspace, CLI, RELEASE
from test_finish import make_cut
from jx import bundles
from jx.files import Error, file_digest, read, write
from jx.finishing import finish
from jx.plan import get_plan, project_dir
from jx.production import produce, Clips
from jx.revisions import propose


class Bundles(Workspace):
    def test_portable_directory_moves_and_validates(self):
        input_video, voice = make_cut(self.root)
        marker = "prompt-private-never-export"
        self.spec["scenes"][0]["prompt"] = marker
        self.save()
        plan = get_plan(self.doc)
        film = finish(self.doc, plan, video=input_video, voice=voice, start=2)
        dest = self.root / "交片 # 01"
        out = bundles.export_bundle(self.doc, plan, dest, compare=input_video, small_previous=True)
        self.assertTrue(Path(out["page"]).is_file())
        self.assertEqual(file_digest(dest / "film.mp4"), film["sha256"])
        self.assertEqual(file_digest(dest / "film.srt"), file_digest(film["subtitles"]))
        self.assertEqual(
            set(p.name for p in dest.iterdir()),
            bundles.REQUIRED | {"film.srt", "previous.mp4", "delivery.json"},
        )
        self.assertTrue(read(dest / "report.json")["previous"]["light"])
        for name in ("index.html", "report.json", "delivery.json", "打开说明.txt"):
            text = (dest / name).read_text(encoding="utf8")
            for private in (marker, str(self.root), voice.name, input_video.name, ".jingxu"):
                self.assertNotIn(private, text)
        portable = self.root / "second location"
        shutil.copytree(dest, portable)
        r = subprocess.run(
            [sys.executable, "-B", CLI, "check-bundle", portable],
            encoding="utf-8",
            capture_output=True,
            timeout=60,
            env={**os.environ, "JINGXU_OFFLINE": "1"},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["bytes"], out["bytes"])
        (portable / "private.txt").write_text("not for sharing", encoding="utf8")
        self.assertEqual(bundles.bundle_check(portable)["extra_files"], ["private.txt"])
        (portable / "index.html").write_text("modified", encoding="utf-8")
        with self.assertRaises(Error) as problem:
            bundles.bundle_check(portable)
        self.assertEqual(problem.exception.code, "bad_bundle")
        with self.assertRaises(Error) as problem:
            bundles.export_bundle(self.doc, plan, portable, video=input_video)
        self.assertEqual(problem.exception.code, "delivery_conflict")

    def test_cap_and_no_implicit_creation(self):
        input_video, voice = make_cut(self.root)
        plan = get_plan(self.doc)
        folder = self.root / "export"
        with self.assertRaises(Error):
            bundles.export_bundle(self.doc, plan, folder, video=input_video, small_previous=True)
        self.assertFalse(folder.exists())
        with self.assertRaises(Error):
            bundles.export_bundle(self.doc, plan, folder, video=input_video, local_mib=0)
        self.assertFalse(folder.exists())
        result = bundles.export_bundle(self.doc, plan, folder, video=input_video)
        self.assertNotIn("previous.mp4", [p.name for p in folder.iterdir()])
        self.assertFalse(result["contacted"])
        self.assertFalse(list(self.root.glob("jx-package-*")))

    def test_public_feedback_roundtrip_without_original_prompt(self):
        source, voice = make_cut(self.root)
        for i, s in enumerate(self.spec["scenes"]):
            s.update(prompt="internal-only-" + str(i), source=source.name, source_in=i * 5)
        self.save()
        plan = get_plan(self.doc)
        produce(plan, project_dir(self.doc, plan), Clips(plan, base=self.root))
        completed = finish(self.doc, plan, voice=voice)
        result = bundles.export_bundle(self.doc, plan, self.root / "sent", review_from="import")
        html = Path(result["feedback"]).read_text(encoding="utf8")
        for term in ("internal-only-", source.name, voice.name, "review.mp4", str(self.root)):
            self.assertNotIn(term, html)
        self.assertIn("film.mp4", html)
        data = json.loads(html.split('type="application/json" id="data">')[1].split("</script>")[0])
        self.assertEqual(data["videoSHA256"], completed["sha256"])
        self.assertTrue(all("seed" not in item for item in data["shots"]))
        if shutil.which("node"):
            metadata = self.root / "extracted.json"
            write(metadata, data)
            decision = self.root / "review.json"
            r = subprocess.run(
                ["node", RELEASE / "tests" / "review_contract.js", metadata, decision],
                timeout=25,
                capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr.decode("utf8", "replace"))
            result = propose(self.doc, review=decision)
            self.assertEqual(result["review_scope"], "video")
            self.assertEqual(result["status"], "manual_recut")
            self.assertEqual(result["direct"], ["enter-001"])
        with self.assertRaises(Error) as error:
            bundles.export_bundle(self.doc, plan, self.root / "mixed", video=source, review_from="import")
        self.assertEqual(error.exception.code, "stale_review")
        self.assertFalse((self.root / "mixed").exists())
