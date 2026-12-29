"""End-to-end offline handoff with a private drive directory and a test-slate renderer."""

import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
from unittest import mock

from support import Workspace
from jx import cloud, worker, media
from jx.files import file_digest, read, write
from jx.plan import get_plan
from jx.slate import slate


class EmulatedEngine:
    def __init__(self, checkout, python, scratch, until):
        self.input = scratch / "demo-input"
        self.input.mkdir(exist_ok=True)
        self.count = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, graph, prefix):
        self.count += 1
        for node in graph.values():
            if node["class_type"] == "LoadImage":
                assert (self.input / node["inputs"]["image"]).exists()
        frames = graph["condition"]["inputs"]["length"]
        dest = self.input / (prefix + ".mp4")
        slate(dest, (320, 180), self.count, frames, 120)
        return dest


class Rehearsal:
    def __init__(self, root):
        self.root = root
        self.active = False
        self.submissions = 0
        self.drive = self.root / "drive" / "MyDrive"
        self.drive.mkdir(parents=True)

    def path(self, path):
        assert str(path).startswith("/content/")
        return self.root / str(path).split("/content/", 1)[1]

    def __call__(self, *args, timeout):
        action = args[0]
        if action == "usage":
            return "Current balance: 55.0 compute units\nUsage rate: 6.75/hr\nActive assignments: 1"
        if action == "new":
            self.name = args[2]
            self.active = True
            return ""
        if action == "sessions":
            return (
                "No active sessions found on server."
                if not self.active
                else f"[{self.name}] endpoint | Hardware: A100"
            )
        assert args[1:3] == ("-s", self.name)
        assert self.active
        if action == "stop":
            self.active = False
        elif action == "exec":
            self.submissions += 1
            archive = self.root / (self.name + ".pyz")
            code = Path(args[4]).read_text(encoding="utf8")
            assert file_digest(archive) in code
            with contextlib.redirect_stdout(io.StringIO()):
                worker._execute(self.root, archive, self.name, 1200)
            path = self.root / (self.name + ".json")
            receipt = read(path)
            if "output" in receipt:
                receipt["output"] = (
                    "/content/" + Path(receipt["output"]).relative_to(self.root).as_posix()
                )
                write(path, receipt)
        elif action == "upload":
            shutil.copyfile(args[3], self.path(args[4]))
        elif action == "download":
            shutil.copyfile(self.path(args[3]), args[4])
        else:
            assert action == "drivemount"
        return ""


class Delivery(Workspace):
    def test_pipeline_from_archived_request_with_fake_resources(self):
        self.spec["scenes"][0].update(refs=[self.fake_png()], prompt="<Picture 1> enters")
        self.save()
        plan = get_plan(self.doc)
        client = Rehearsal(self.root / "emulated-vm")

        def render(limit):
            approval = cloud.preview(plan, max_cu=8, fetch=True, limit=limit)["approval_id"]
            return cloud.run(
                self.doc,
                plan,
                execute=True,
                allow_drive=True,
                accept_h3=True,
                max_cu=8,
                client=client,
                fetch=True,
                limit=limit,
                confirm=approval,
            )

        with (
            mock.patch.object(worker.os.path, "ismount", return_value=True),
            mock.patch.object(worker, "inspect_vm", return_value={"gpu": "SIMULATOR"}),
            mock.patch.object(worker, "setup", return_value=(self.root, Path(sys.executable))),
            mock.patch.object(worker, "prepare_weights", return_value=None),
            mock.patch.object(worker, "Engine", EmulatedEngine),
        ):
            part = render(1)
            self.assertEqual(part["status"], "paused")
            self.assertEqual(part["report"]["prepared_models"], ["encoder", "image", "ref", "sound"])
            self.assertTrue(part["released"])
            self.assertTrue(Path(part["review"]).exists())
            self.assertEqual(media.probe(Path(part["review"]).with_name("review.mp4"))["frames"], 120)
            self.assertFalse(client.active)
            complete = render(None)
            self.assertEqual(complete["report"]["prepared_models"], ["encoder", "fl", "image", "sound"])
            with (
                mock.patch.object(worker, "setup", side_effect=AssertionError("unnecessary setup")),
                mock.patch.object(
                    worker, "prepare_weights", side_effect=AssertionError("unnecessary weights")
                ),
                mock.patch.object(worker, "Engine", side_effect=AssertionError("unnecessary render")),
            ):
                cached = render(None)
            self.assertEqual(cached["report"]["prepared_models"], [])
            self.assertEqual(cached["report"]["reused"], 2)
            self.assertEqual(cached["download"]["received"], 0)
            self.assertEqual(cached["delivery"], "film_verified")
        self.assertEqual(complete["status"], "complete")
        self.assertEqual(complete["report"]["reused"], 1)
        self.assertEqual(complete["report"]["new"], 1)
        self.assertTrue(complete["released"])
        self.assertFalse(client.active)
        self.assertEqual(client.submissions, 3)
        self.assertTrue(Path(complete["review"]).is_file())
        self.assertEqual(media.verify(complete["local"], 240)["frames"], 240)
        self.assertTrue(Path(complete["local"]).with_suffix(".srt").is_file())
        self.assertEqual(file_digest(complete["local"]), complete["report"]["sha256"])

    def test_actual_batch_adds_only_new_weight_families(self):
        self.spec["scenes"][1].update(
            join="motion", refs=[self.fake_png()], prompt="<Picture 1> lighthouse"
        )
        self.spec["turbo"] = True
        self.save()
        plan = get_plan(self.doc)
        client = Rehearsal(self.root / "emulated-vm")
        calls = []

        def prepare(one, *args, loaded):
            calls.append((one["shots"][0]["mode"], sorted(loaded)))

        with (
            mock.patch.object(worker.os.path, "ismount", return_value=True),
            mock.patch.object(worker, "inspect_vm", return_value={"gpu": "SIMULATOR"}),
            mock.patch.object(worker, "setup", return_value=(self.root, Path(sys.executable))) as setup,
            mock.patch.object(worker, "prepare_weights", side_effect=prepare),
            mock.patch.object(worker, "Engine", EmulatedEngine),
        ):
            approval = cloud.preview(plan, max_cu=5)["approval_id"]
            result = cloud.run(
                self.doc,
                plan,
                execute=True,
                allow_drive=True,
                accept_h3=True,
                max_cu=5,
                client=client,
                confirm=approval,
            )
        setup.assert_called_once()
        self.assertEqual(
            calls, [("text", []), ("reference", ["encoder", "fl", "image", "sound", "turbo_fl"])]
        )
        self.assertEqual(len(result["report"]["prepared_models"]), 7)
        self.assertEqual(result["delivery"], "review_only")
        self.assertEqual(result["session"], "released")
        self.assertFalse(client.active)

    def test_no_user_application_code_in_upload(self):
        name = "jx-" + "4" * 16
        z = self.root / (name + ".pyz")
        cloud.package(z, self.doc, get_plan(self.doc), name, None, False)
        r = subprocess.run(
            [sys.executable, "-B", str(z)],
            capture_output=True,
            timeout=12,
            encoding="utf-8",
            errors="replace",
            env={**__import__("os").environ, "PYTHONUTF8": "1"},
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("离线", r.stderr)
        self.assertNotIn("ModuleNotFound", r.stderr)
