"""Treat deliberate cuts, steady movement and isolated guide glitches differently."""

from support import Workspace
from jx import media, quality
from jx.files import read, Error
from jx.plan import get_plan


class Seams(Workspace):
    def test_fast_steady_motion_and_borderline_values(self):
        frames = [9.0] * 240
        self.assertFalse(quality.picture_change(frames, 120, "motion")["review"])
        for offset in (-2, -1, 0, 1, 2):
            values = frames.copy()
            values[120 + offset] = 26.9
            self.assertFalse(quality.picture_change(values, 120, "motion")["review"])
            values[120 + offset] = 27
            peak = quality.picture_change(values, 120, "continue")
            self.assertTrue(peak["review"])
            self.assertEqual(peak["peak_frame"], 120 + offset)
            self.assertEqual(peak["adjacent_pct"], 9)
            self.assertIsNone(quality.picture_change(values, 120, "cut"))
        values = [0.0] * 240
        values[119] = 11
        self.assertFalse(quality.picture_change(values, 120, "motion")["review"])
        values[123] = 91
        self.assertFalse(quality.picture_change(values, 120, "continue")["review"])

    def test_missing_or_invalid_measurements_fail_visible(self):
        log = self.root / "picture.txt"
        log.write_text("lavfi.scd.mafd=1.00\n", encoding="utf8")
        with self.assertRaises(Error):
            quality.differences(log, 2)
        log.write_text("lavfi.scd.mafd=NaN\n", encoding="utf8")
        with self.assertRaises(Error):
            quality.differences(log, 1)

    def test_actual_luma_change_on_continuation_but_not_cut(self):
        video = self.root / "突然变化.mp4"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=128x72:r=24:d=10",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=cl=stereo:r=48000:d=10",
            "-vf",
            "drawbox=color=white:t=fill:enable='gte(n,121)'",
            "-threads",
            "2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            video,
        )
        for join in ("continue", "motion", "cut"):
            self.spec["scenes"][1]["join"] = join
            self.save()
            plan = get_plan(self.doc)
            result = quality.inspect_cut(self.doc, plan, video=video)
            detail = read(result["report"])
            jumps = [s for s in detail["alerts"] if s["type"] == "picture_jump"]
            if join == "cut":
                self.assertFalse(jumps)
                self.assertIsNone(detail["cuts"][0]["picture_change"])
            else:
                self.assertEqual(len(jumps), 1)
                self.assertEqual((jumps[0]["peak_frame"], jumps[0]["cut_frame"]), (121, 120))
                self.assertGreater(jumps[0]["peak_pct"], 20)
                self.assertTrue(detail["cuts"][0]["picture_change"]["review"])
