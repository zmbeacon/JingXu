"""Playback, retiming, audio and subtitle acceptance with real offline FFmpeg fixtures."""

from array import array
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

from support import Workspace, CLI, RELEASE
from jx import media, quality
from jx.files import Error, read, file_digest
from jx.finishing import finish, caption_info, master_path
from jx.plan import get_plan, compile_plan, project_dir


def make_cut(folder):
    video = folder / "movie # 中文.mp4"
    voice = folder / "测试音.wav"
    media.ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x180:rate=24:duration=10",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=700:sample_rate=48000:duration=10",
        "-vf",
        "drawbox=color=black:t=fill:enable='between(t,2,3.9)'",
        "-af",
        "volume=0:enable='between(t,4.8,8.0)'",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "aac",
        video,
    )
    media.ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1300:sample_rate=44100:duration=2",
        "-c:a",
        "pcm_s16le",
        voice,
    )
    return video, voice


def spectrum(filename, start, end, hz):
    pcm = media.ffmpeg(
        "-i",
        filename,
        "-vn",
        "-af",
        f"atrim=start={start}:end={end}",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-",
    )
    signal = array("h", pcm)
    if sys.byteorder != "little":
        signal.byteswap()
    step = math.pi * 2 * hz / 48000
    a = sum(v * math.sin(i * step) for i, v in enumerate(signal))
    b = sum(v * math.cos(i * step) for i, v in enumerate(signal))
    return math.sqrt(a * a + b * b) / len(signal)


def picture(movie):
    return media.ffmpeg("-i", movie, "-map", "0:v:0", "-c:v", "copy", "-f", "hash", "-")


class FinishingTests(Workspace):
    def with_cues(self):
        for s in self.spec["scenes"]:
            s.pop("subtitle", None)
            s["cues"] = [
                dict(start=0.25, end=2.5, text="第一句 · 海边"),
                dict(start=2.5, end=5, text="第二句 & 远方"),
            ]
        self.save()
        return get_plan(self.doc)

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", CLI, *args],
            capture_output=True,
            timeout=45,
            encoding="utf8",
            env={**os.environ, "JINGXU_OFFLINE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_timed_cues_relative_to_scene(self):
        plan = self.with_cues()
        self.assertEqual([i["start"] for i in plan["subtitles"]], [6, 60, 126, 180])
        self.assertEqual([i["end"] for i in plan["subtitles"]], [60, 120, 180, 240])
        self.assertIn(b"00:00:05,250 --> 00:00:07,500", media.subtitles(plan["subtitles"]))
        scene = self.spec["scenes"][0]
        for bad in [
            [{"start": 0, "end": 1, "text": "A"}, {"start": 0.5, "end": 2, "text": "B"}],
            [{"start": 0, "end": 5.25, "text": "A"}],
            [{"start": 1.03, "end": 4, "text": "A"}],
            [{"start": 0, "end": 2, "text": " "}],
            [{"start": 0, "end": 1, "text": "X", "other": 0}],
            [{"start": 2, "end": 1, "text": "A"}],
            None,
        ]:
            scene["cues"] = bad
            with self.assertRaises(Error):
                compile_plan(self.spec, self.root)
        scene.update(subtitle="不能同时使用", cues=[])
        with self.assertRaises(Error):
            compile_plan(self.spec, self.root)

    def test_subtitle_and_picture_preserved(self):
        plan = self.with_cues()
        video, voice = make_cut(self.root)
        original = file_digest(video)
        first = self.cli("finish", self.doc, "--video", video)
        target = Path(first["output"])
        self.assertEqual(picture(video), picture(target))
        self.assertEqual(first["subtitle_count"], 4)
        self.assertEqual(caption_info(target)[0]["tags"]["language"], "zho")
        embedded = (
            media.ffmpeg("-i", target, "-map", "0:s:0", "-f", "srt", "-").decode("utf8").replace("\r", "")
        )
        self.assertEqual(embedded.strip(), media.subtitles(plan["subtitles"]).decode("utf-8").strip())
        self.assertTrue(finish(self.doc, plan, video=video)["reused"])
        other = finish(self.doc, plan, video=video, embed=False)
        self.assertEqual(caption_info(other["output"]), [])
        self.assertTrue(Path(other["subtitles"]).exists())
        self.assertEqual(master_path(self.doc, plan, kind="finish"), Path(other["output"]))
        self.assertEqual(file_digest(video), original)
        self.assertTrue(target.exists())
        self.assertEqual(self.cli("status", self.doc, "--kind", "finish")["sha256"], other["sha256"])
        self.assertGreater(self.cli("storage", self.doc)["unique_bytes"], 0)

    def test_voice_mix_and_duck_are_audibly_distinct(self):
        plan = self.with_cues()
        video, voice = make_cut(self.root)
        ids = set()
        output = {}
        for mode in ("replace", "mix", "duck"):
            item = finish(self.doc, plan, video=video, voice=voice, mode=mode, start=1.25)
            output[mode] = item["output"]
            ids.add(item["sha256"])
            self.assertEqual(item["media"]["audio_seconds"], 10.0)
            self.assertEqual(picture(video), picture(item["output"]))
            self.assertGreater(spectrum(item["output"], 1.75, 2.25, 1300), 900)
            self.assertLess(spectrum(item["output"], 0, 0.75, 1300), 2)
        self.assertEqual(len(ids), 3)
        self.assertLess(spectrum(output["replace"], 1.75, 2.25, 700), 2)
        level_mix = spectrum(output["mix"], 1.75, 2.25, 700)
        level_duck = spectrum(output["duck"], 1.75, 2.25, 700)
        self.assertGreater(level_mix, 500)
        self.assertLess(level_duck, level_mix * 0.8)
        self.assertGreater(spectrum(output["duck"], 0.25, 0.75, 700), 500)

    def test_overrun_offset_and_changed_file_do_not_replace(self):
        video, voice = make_cut(self.root)
        plan = get_plan(self.doc)
        for extra in [
            dict(start=9, voice=voice),
            dict(start=0.1, voice=voice),
            dict(mode="mix"),
            dict(voice=voice, bed_db=50),
            dict(start=1),
            dict(voice=self.root / "missing.wav"),
        ]:
            with self.subTest(extra=extra), self.assertRaises(Error):
                finish(self.doc, plan, video=video, **extra)
        result = finish(self.doc, plan, video=video)
        target = Path(result["output"])
        target.write_bytes(b"externally modified")
        with self.assertRaises(Error) as problem:
            finish(self.doc, plan, video=video)
        self.assertEqual(problem.exception.code, "changed_media")
        self.assertEqual(target.read_bytes(), b"externally modified")

    def test_qc_content_and_comparison_page(self):
        self.spec["title"] = "校准 </script><img src=bad> # 片"
        plan = self.with_cues()
        video, voice = make_cut(self.root)
        cut = finish(self.doc, plan, video=video)
        result = self.cli("qc", self.doc, "--kind", "finish", "--compare", video)
        self.assertEqual((result["status"], result["cuts"], result["contacted"]), ("review", 1, False))
        report = read(result["report"])
        self.assertEqual({a["type"] for a in report["alerts"]}, {"black", "freeze", "silence", "jump"})
        self.assertEqual(report["clock"]["picture"]["units"], 240)
        self.assertEqual(report["clock"]["sound"]["units"], 480000)
        self.assertEqual(report["previous"]["clock"]["picture"]["off_grid"], 0)
        self.assertEqual(report["cuts"][0]["frame"], 120)
        self.assertEqual(report["sha256"], file_digest(cut["output"]))
        html = Path(result["page"]).read_text(encoding="utf8")
        self.assertNotIn("</script><img", html)
        self.assertIn("data:image/jpeg;base64,", html)
        self.assertIn("movie%20%23%20", html)
        self.assertNotIn(str(self.root), html)
        self.assertFalse((project_dir(self.doc, plan) / "cloud").exists())
        if shutil.which("node"):
            js = subprocess.run(
                ["node", RELEASE / "tests" / "quality_contract.js", result["page"]],
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(js.returncode, 0, js.stderr.decode("utf8", "replace"))

    def test_identical_interval_start_at_file_end(self):
        text = (
            "[Parsed_freezedetect_2 @ 0x00] lavfi.freezedetect.freeze_start: 3.0\n"
            "[silencedetect @ 0x00] silence_start: 0\n"
            "[blackdetect @ 0x00] black_start:0 black_end:0.1 black_duration:0.1"
        )
        self.assertEqual(
            quality.intervals(text, 10),
            [{"type": "silence", "start": 0, "end": 10}, {"type": "freeze", "start": 3, "end": 10}],
        )

    def test_all_449_boundaries_have_exactly_two_frames(self):
        cuts = list(range(96, 43200, 96))
        expression = quality.select_seams(cuts)
        self.assertEqual(len(cuts), 449)
        self.assertLess(len(expression), 24500)
        raw = media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=black:s=32x16:r=24:d=1800",
            "-vf",
            f"select='{expression}'",
            "-fps_mode",
            "passthrough",
            "-c:v",
            "rawvideo",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "-",
        )
        self.assertEqual(len(raw), 898 * 768)

    def test_presentation_clock_detects_shift(self):
        mock = [
            b"best_effort_timestamp_time=0\nbest_effort_timestamp_time=0.141667\n",
            b"best_effort_timestamp_time=0|nb_samples=2000\nbest_effort_timestamp_time=0.041667|nb_samples=2000\n",
        ]
        with patch.object(media, "call", side_effect=mock):
            result = quality.clock_audit("dummy", 2)
        self.assertEqual(result["picture"]["off_grid"], 1)
        self.assertEqual(result["sound"]["off_grid"], 0)
