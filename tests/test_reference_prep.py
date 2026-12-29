"""Track separation must happen locally, before reference files are declared for upload."""

import json
from pathlib import Path
import zipfile

from support import Workspace
from test_finish import make_cut
from jx import cloud, media
from jx.files import Error, file_digest
from jx.plan import get_plan
from jx.reference_prep import prepare


class References(Workspace):
    def test_visual_only_audio_only_and_package_scope(self):
        original, _ = make_cut(self.root)
        before = file_digest(original)
        dest = self.root / "refs"
        result = {}
        for kind in ("video", "audio"):
            clip = prepare(original, dest, kind, start=2.25, seconds=2.5)
            result[kind] = clip
            facts = json.loads(
                media.call(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "stream=codec_type",
                        "-of",
                        "json",
                        clip["output"],
                    ]
                )
            )
            self.assertEqual(facts["streams"], [{"codec_type": kind}])
            self.assertFalse(clip["contacted"])
        video = Path(result["video"]["output"])
        self.assertEqual(media.probe(video)["frames"], 60)
        self.assertEqual(file_digest(original), before)
        self.spec["scenes"][0].update(videos=[video.relative_to(self.root).as_posix()])
        self.save()
        p = get_plan(self.doc)
        archive = self.root / "job.pyz"
        cloud.package(archive, self.doc, p, "jx-" + "c" * 16, 1, False)
        with zipfile.ZipFile(archive) as z:
            files = [name for name in z.namelist() if name.startswith("input/blobs/")]
        self.assertEqual(files, ["input/blobs/" + file_digest(video)])
        self.assertNotIn("input/blobs/" + before, files)
        self.assertNotIn("input/blobs/" + result["audio"]["sha256"], files)

    def test_too_short_or_outside_bounds(self):
        original, _ = make_cut(self.root)
        for kind, offset, length in (
            ("video", 2, 1),
            ("audio", 0, 18),
            ("audio", 9, 2),
            ("video", 9, 2),
            ("video", 0.14, 2),
        ):
            with self.assertRaises(Error):
                prepare(original, self.root / "refs", kind, start=offset, seconds=length)
        self.assertFalse(list((self.root / "refs").glob("ref-*")))
