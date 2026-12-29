import hashlib
import time
from pathlib import Path

from support import Workspace
from jx import cloud, delivery, observer
from jx.files import Error, file_digest, write


class WatchTests(Workspace):
    job = "jx-abab010112123434"
    header = {"rate": 6.73, "balance": 50, "active": 1}

    def test_changing_cost_never_extends_time(self):
        current = [0]
        b = observer.Budget(self.header, 2, 60, 0, clock=lambda: current[0])
        first = b.sample(self.header)["seconds_left"]
        current[0] += 60
        second = b.sample(dict(self.header, rate=13, balance=49))["seconds_left"]
        self.assertLess(second, first - 60)
        self.assertLessEqual(second, 250)
        current[0] += 35
        third = b.sample(dict(self.header, rate=3, balance=48.65))["seconds_left"]
        self.assertLessEqual(third, second - 34)
        self.assertGreater(b.observed, 1)
        b.sample(dict(self.header, balance=48))
        with self.assertRaises(Error):
            b.left()

    def test_ambiguous_submission_observed_once(self):
        calls = []

        def cli(*args, timeout):
            calls.append(args[0])
            if args[0] == "exec":
                raise Error("Lost response", "cloud_timeout")
            if args[0] == "usage":
                return "Current balance: 49.80\nUsage rate: 6.73/hr\nActive assignments: 1"
            if args[0] == "download":
                write(args[-1], {"job": self.job, "status": "complete", "extra": "private string"})

        b = observer.Budget(self.header, 4, 60, time.monotonic())
        b.sample(self.header)
        state = {}
        obs = observer.Observer(cli, self.job, self.root, self.root, b, state, cloud.usage, interval=0.01)
        result = obs.run("dummy")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(calls.count("exec"), 1)
        self.assertEqual(calls.count("download"), 2)
        self.assertEqual(state["progress"]["status"], "complete")
        self.assertNotIn("extra", state["progress"])

    def test_pause_sent_once_on_progress(self):
        calls = []
        b = observer.Budget(self.header, 5, 60, time.monotonic())
        b.sample(self.header)

        def cli(*args, timeout):
            calls.append(args[0])
            if args[0] == "exec":
                time.sleep(0.08)
            if args[0] == "usage":
                return "Current balance: 49.80\nUsage rate: 6.73/hr\nActive assignments: 1"
            if args[0] == "download":
                state = "recorded" if args[3].endswith("progress.json") else "paused"
                write(args[-1], {"job": self.job, "status": state, "new": 1})

        state = {}
        write(self.root / "pause.json", {"run": self.job})
        obs = observer.Observer(cli, self.job, self.root, self.root, b, state, cloud.usage, interval=0.01)
        result = obs.run("dummy")
        self.assertEqual(calls.count("exec"), 1)
        self.assertEqual(calls.count("upload"), 1)
        self.assertEqual(calls.count("usage"), 1)
        self.assertEqual(state["pause_reason"], "user")
        self.assertEqual(result["status"], "paused")

    def test_bad_meter_stops(self):
        b = observer.Budget(self.header, 3, 60, time.monotonic())
        self.assertRaises(Error, b.sample, dict(self.header, rate=0))

    def test_no_other_folder(self):
        p = "/content/drive/MyDrive/JingXu/letter/h3/"
        for bad in [
            "../photo.png",
            p + "../secret",
            p + "exports/other.mp4",
            p + "exports/film-1111111111111111.mp4\n?",
            p + "screenings/" + ("a" * 24) + "/index.html",
        ]:
            with self.assertRaises(Error):
                delivery.validated_source("letter", bad)

    def test_large_transfer_with_retry(self):
        # Generate deterministic media-like bytes without needing GPU, a network or a model.
        srcfile = self.root / "big.raw"
        with srcfile.open("wb") as f:
            for i in range(35):
                f.write(bytes([i]) * (1024**2))
            f.write(b"123")
        length = srcfile.stat().st_size
        h = file_digest(srcfile)
        expected = "/content/drive/MyDrive/JingXu/letter/h3/exports/film-" + h[:16] + ".mp4"
        calls = []

        class LocalFileCLI:
            current = None
            short = True

            def __call__(local, *args, timeout):
                calls.append(args[0])
                if args[0] == "exec":
                    text = Path(args[4]).read_text(encoding="ascii")
                    compile(text, "piece.py", "exec")
                    import json

                    params = json.loads(text.splitlines()[0].split(" ", 2)[-1])
                    self.assertEqual(params["file"], expected)
                    with srcfile.open("rb") as source:
                        source.seek(params["offset"])
                        local.current = source.read(params["length"])
                    return
                self.assertEqual(args[0], "download")
                data = local.current
                if local.short and len(calls) > 2:
                    data = data[:-2]
                    local.short = False
                Path(args[-1]).write_bytes(data)

        b = observer.Budget(self.header, 3, 60, time.monotonic())
        b.sample(self.header)
        c = LocalFileCLI()
        pull = delivery.Puller(c, self.job, "letter", self.root, b, 60 * 1024**2)
        output = self.root / "complete.mp4"
        pull.get(expected, output, length, h)
        self.assertEqual(file_digest(output), h)
        self.assertEqual(calls.count("exec"), 6)
        self.assertEqual(calls.count("download"), 6)
        self.assertEqual(pull.available, 60 * 1024**2 - length)
        pull.get(expected, output, length, h)
        self.assertEqual(calls.count("exec"), 6)
        with self.assertRaises(Error) as err:
            pull.get(expected, self.root / "other.mp4", length, h)
        self.assertEqual(err.exception.code, "local_limit")

    def test_validation_failure_never_replaces_previous(self):
        old = self.root / "original.mp4"
        old.write_bytes(b"previous")

        def cli(*args, timeout):
            Path(args[-1]).write_bytes(b"BAD")

        b = observer.Budget(self.header, 3, 60, time.monotonic())
        b.sample(self.header)
        pull = delivery.Puller(cli, self.job, "letter", self.root, b, 1024)
        with self.assertRaises(Error):
            pull.get(
                "/content/drive/MyDrive/JingXu/letter/h3/exports/film-aaaaaaaaaaaaaaaa.mp4",
                old,
                3,
                hashlib.sha256(b"OK!").hexdigest(),
            )
        self.assertEqual(old.read_bytes(), b"previous")
