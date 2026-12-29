"""Sample-level checks for optional local post sound, never requiring a speech model."""

from array import array
import math
import sys
import wave

from support import Workspace
from jx import media
from jx.files import Error
from jx.finishing import caption_info, finish
from jx.plan import get_plan
from jx.sound_edit import hard_cuts, write_envelope
from test_finish import picture, spectrum


def rms_windows(path, seconds):
    data = media.ffmpeg(
        "-i", path, "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", "-f", "s16le", "-"
    )
    signal = array("h", data)
    if sys.byteorder != "little":
        signal.byteswap()
    out = []
    for time in seconds:
        center = round(time * 48000)
        window = signal[center - 96 : center + 96]
        out.append(math.sqrt(sum(n * n for n in window) / len(window)))
    return out


class SoundEdits(Workspace):
    def sound(self):
        film = self.root / "test.mp4"
        ambience = self.root / "ambience.wav"
        voice = self.root / "calibration.wav"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=160x90:d=10:r=24",
            "-f",
            "lavfi",
            "-i",
            "sine=f=700:r=48000:d=10",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-ac",
            "2",
            film,
        )
        for name, note, length in ((ambience, 1500, 10), (voice, 1100, 3)):
            media.ffmpeg("-f", "lavfi", "-i", f"sine=f={note}:r=44100:d={length}", "-ac", "1", name)
        self.spec["scenes"][1]["join"] = "cut"
        self.save()
        return get_plan(self.doc), film, ambience, voice

    def test_independent_cut_attenuates_only_source(self):
        plan, film, ambience, voice = self.sound()
        clear = finish(self.doc, plan, video=film, declick_ms=16)
        positions = (4.90, 5.0, 5.10)
        ref = rms_windows(film, positions)
        actual = rms_windows(clear["output"], positions)
        self.assertLess(actual[1], 0.12 * ref[1])
        self.assertLess(abs(actual[0] - ref[0]), 50)
        self.assertLess(abs(actual[2] - ref[2]), 50)
        self.assertEqual(picture(clear["output"]), picture(film))
        self.assertEqual(clear["recipe"]["softened_cuts"], [120])
        mix = finish(
            self.doc,
            plan,
            video=film,
            voice=voice,
            start=4,
            mode="mix",
            ambience=ambience,
            ambience_db=-9,
            declick_ms=20,
        )
        self.assertGreater(rms_windows(mix["output"], [5])[0], 300)
        self.assertGreater(spectrum(mix["output"], 4.25, 4.75, 1100), 500)
        self.assertGreater(spectrum(mix["output"], 7.5, 8.0, 1500), 80)
        self.assertEqual(caption_info(mix["output"])[0]["codec_name"], "mov_text")
        self.assertEqual(mix["media"]["audio_seconds"], 10)
        self.assertTrue(
            finish(
                self.doc,
                plan,
                video=film,
                voice=voice,
                start=4,
                mode="mix",
                ambience=ambience,
                ambience_db=-9,
                declick_ms=20,
            )["reused"]
        )

    def test_no_looping_or_implicit_input(self):
        plan, film, ambience, voice = self.sound()
        for opts in [
            {"ambience": voice},
            {"voice": voice, "mode": "replace", "ambience": ambience},
            {"ambience_db": -7},
            {"declick_ms": 51},
            {"declick_ms": -1},
        ]:
            with self.subTest(options=opts), self.assertRaises(Error):
                finish(self.doc, plan, video=film, **opts)
        result = finish(self.doc, plan, video=film, ambience=ambience)
        self.assertEqual(result["media"]["frames"], 240)
        self.assertIsNotNone(result["recipe"]["ambience"])

    def test_do_not_dip_continuous_sound(self):
        plan = get_plan(self.doc)
        self.assertFalse(hard_cuts(plan))
        first, last = plan["shots"]
        first.update(source_sha256="abc", source_frame=24)
        last.update(source_sha256="abc", source_frame=144, join="cut")
        self.assertFalse(hard_cuts(plan))
        last["source_frame"] += 1
        self.assertEqual(hard_cuts(plan), [120])

    def test_envelope_30_minutes_449_cuts(self):
        path = self.root / "env.wav"
        write_envelope(path, 43200, list(range(96, 43200, 96)), 35)
        with wave.open(str(path), "rb") as w:
            self.assertEqual(w.getframerate(), 2400)
            self.assertEqual(w.getnframes(), 4320000)
            for index in (96, 192, 43104):
                w.setpos(index * 100)
                self.assertEqual(w.readframes(1), b"\0\0")
        self.assertLess(path.stat().st_size, 9 * 1024**2)
