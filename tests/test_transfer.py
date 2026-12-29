"""No credentials. Each simulated interruption loses its temporary CLI and job identifier."""

import hashlib
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

from support import Workspace
from test_cloud import FakeCLI
from jx import chunks, cloud, delivery, media, observer, storage
from jx.files import Error, file_digest, read, write
from jx.plan import get_plan, project_dir
from jx.finishing import master_path


class FileCLI:
    def __init__(self, source, fail_at=None):
        self.source = source
        self.failed_at = fail_at
        self.offsets = []

    def __call__(self, *args, timeout):
        assert timeout > 0
        if args[0] == "exec":
            line = Path(args[4]).read_text(encoding="ascii").splitlines()[0]
            self.meta = json.loads(line.split(" ", 2)[2])
            return
        assert args[0] == "download"
        pos = self.meta["offset"]
        self.offsets.append(pos)
        if pos == self.failed_at:
            raise Error("simulated connection loss", "cloud_timeout")
        with self.source.open("rb") as f:
            f.seek(pos)
            Path(args[-1]).write_bytes(f.read(self.meta["length"]))


class TransferTests(Workspace):
    def setup_film(self):
        self.size = chunks.CHUNK_SIZE
        self.film = self.root / "source.mp4"
        with self.film.open("wb") as f:
            for i in range(3):
                f.write(bytes([19 + i]) * self.size)
            f.write(b"final bytes")
        self.expected = self.film.stat().st_size
        self.digest = file_digest(self.film)
        self.blocks = chunks.proof(self.film, self.digest)
        self.source = "/content/drive/MyDrive/JingXu/letter/h3/exports/film-" + self.digest[:16] + ".mp4"
        self.dest = self.root / "downloads" / "received.mp4"

    def transfer(self, job, fail=None):
        client = FileCLI(self.film, fail)
        header = {"rate": 6.7, "balance": 99, "active": 1}
        budget = observer.Budget(header, 4, 40, time.monotonic())
        budget.sample(header)
        tmp = self.root / str(job)
        tmp.mkdir()
        return delivery.Puller(client, "jx-" + str(job) * 16, "letter", tmp, budget, 32 * 1024**2), client

    def stop_after_two(self):
        self.setup_film()
        pull, client = self.transfer(1, 2 * self.size)
        with self.assertRaises(Error) as problem:
            pull.get(self.source, self.dest, self.expected, self.digest, blocks=self.blocks)
        self.assertEqual(problem.exception.code, "cloud_timeout")
        self.assertEqual(client.offsets, [0, self.size, 2 * self.size, 2 * self.size])
        self.assertFalse(self.dest.exists())
        stage = next(self.dest.parent.rglob("*.part"))
        self.assertEqual(stage.stat().st_size, 2 * self.size)
        return stage

    def test_new_job_resumes_across_processes(self):
        self.stop_after_two()
        pull, client = self.transfer(2)
        result = pull.get(self.source, self.dest, self.expected, self.digest, blocks=self.blocks)
        self.assertEqual(client.offsets, [self.size * 2, self.size * 3])
        self.assertEqual(result["reused"], self.size * 2)
        self.assertEqual(result["received"] + result["reused"], self.expected)
        self.assertEqual(file_digest(self.dest), self.digest)
        self.assertFalse(list(self.dest.parent.rglob("*.part")))

    def test_tampered_partial_rereads_only_bad_ranges(self):
        stage = self.stop_after_two()
        with stage.open("r+b") as stream:
            stream.seek(73)
            stream.write(b"BAD!")
        pull, client = self.transfer(3)
        result = pull.get(self.source, self.dest, self.expected, self.digest, blocks=self.blocks)
        self.assertEqual(client.offsets, [0, self.size * 2, self.size * 3])
        self.assertEqual(result["reused"], self.size)
        self.assertEqual(file_digest(self.dest), self.digest)

    def test_bad_journal_preserved(self):
        stage = self.stop_after_two()
        journal = next(stage.parent.glob("*.json"))
        write(journal, dict(read(journal), size=100))
        pull, client = self.transfer(4)
        with self.assertRaises(Error) as problem:
            pull.get(self.source, self.dest, self.expected, self.digest, blocks=self.blocks)
        self.assertEqual(problem.exception.code, "bad_journal")
        self.assertFalse(client.offsets)
        self.assertTrue(stage.exists())

    def test_missing_proof_and_whole_file_failures(self):
        out = self.root / "copy.mp4"
        digest = hashlib.sha256(b"ok!").hexdigest()
        for invalid in [[], [1], "not_an_array", ["f" * 64]]:
            with self.assertRaises(Error):
                chunks.receive_file(out, 3, digest, lambda pos, n: b"Bad", blocks=invalid)
            self.assertFalse(out.exists())
        with self.assertRaises(Error) as problem:
            chunks.receive_file(out, 3, digest, lambda pos, n: b"BAD")
        self.assertEqual(problem.exception.code, "bad_delivery")
        self.assertFalse(out.exists())
        result = chunks.receive_file(out, 3, digest, lambda pos, n: b"ok!")
        self.assertEqual(result["received"], 3)
        self.assertEqual(out.read_bytes(), b"ok!")

    def test_existing_protected_and_capacity_checked(self):
        self.setup_film()
        self.dest.parent.mkdir()
        self.dest.write_bytes(b"earlier version")
        pull, client = self.transfer(1)
        with self.assertRaises(Error) as problem:
            pull.get(self.source, self.dest, self.expected, self.digest, blocks=self.blocks)
        self.assertEqual(problem.exception.code, "delivery_conflict")
        self.assertEqual(self.dest.read_bytes(), b"earlier version")
        self.assertFalse(client.offsets)
        with patch.object(chunks.shutil, "disk_usage", return_value=type("Usage", (), {"free": 3000})()):
            with self.assertRaises(Error) as problem:
                pull.get(self.source, self.dest.with_name("new.mp4"), self.expected, self.digest)
            self.assertEqual(problem.exception.code, "local_limit")
        self.assertFalse(client.offsets)

    def test_explicit_local_handoff_keeps_session_state(self):
        path = self.root / "delivered film.mp4"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=green:size=64x64:d=10:r=24",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=cl=stereo:r=48000:d=10",
            "-threads",
            "2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            path,
        )
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan) / "cloud"
        state = {"status": "unconfirmed", "job": "jx-" + "7" * 16, "released": False}
        write(base / "latest.json", state)
        report = {
            "status": "complete",
            "project": plan["project"],
            "revision": plan["revision"],
            "job": "jx-" + "6" * 16,
            "sha256": file_digest(path),
            "output_bytes": path.stat().st_size,
        }
        report["blocks"] = chunks.proof(path, report["sha256"])
        receipt = self.root / "my_job.json"
        write(receipt, report)
        result = delivery.receive(base, plan, path, receipt=receipt)
        self.assertEqual(master_path(self.doc, plan, kind="cloud"), Path(result["local"]))
        self.assertEqual(read(base / "latest.json"), state)
        self.assertFalse(result["contacted"])
        self.assertTrue(Path(result["local"]).with_suffix(".srt").is_file())
        self.assertEqual(delivery.receive(base, plan, path, receipt=receipt)["download"]["received"], 0)
        write(receipt, dict(report, revision="f" * 20))
        with self.assertRaises(Error) as problem:
            delivery.receive(base, plan, path, receipt=receipt)
        self.assertEqual(problem.exception.code, "bad_receipt")

    def test_space_is_read_only_and_deduplicates_links(self):
        base = self.root / "project"
        self.assertEqual(storage.inventory(base)["bytes"], 0)
        self.assertFalse(base.exists())
        path = base / "import" / "shots" / "s01" / "piece.mov"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"0123456789")
        partial = base / "cloud" / "downloads" / ".transfer" / "tmp.part"
        partial.parent.mkdir(parents=True)
        partial.write_bytes(b"abc")
        self.assertEqual(storage.inventory(base)["unique_bytes"], 13)
        self.assertIn("transfer", {v["type"] for v in storage.inventory(base)["groups"]})
        try:
            os.link(path, base / "other.mov")
        except OSError:
            return
        stats = storage.inventory(base)
        self.assertEqual(stats["bytes"], 23)
        self.assertEqual(stats["unique_bytes"], 13)
        self.assertTrue(path.is_file() and partial.is_file())


class Confirmation(Workspace):
    def test_approval_binds_budget_versions_and_copies(self):
        plan = get_plan(self.doc)
        fake = FakeCLI()

        def run(**opts):
            flags = dict(execute=True, allow_drive=True, accept_h3=True, max_cu=2, client=fake)
            return cloud.run(self.doc, get_plan(self.doc), **dict(flags, **opts))

        self.assertIsNone(cloud.preview(plan)["approval_id"])
        approval = cloud.preview(plan, max_cu=2)["approval_id"]
        for overrides in [
            {"minutes": 10},
            {"limit": 2},
            {"cache": True},
            {"fetch": True},
            {"max_cu": 3},
            {"local_mib": 64},
            {"review_copy": False},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(Error) as problem:
                run(confirm=approval, **overrides)
            self.assertEqual(problem.exception.code, "approval_mismatch")
        self.spec["scenes"][0]["prompt"] = "变动一行后再提交"
        self.save()
        with self.assertRaises(Error) as problem:
            run(confirm=approval)
        self.assertEqual(problem.exception.code, "approval_mismatch")
        self.assertEqual(fake.steps, [])

    def test_unknown_assignment_never_means_released(self):
        def mock_sessions(*args, timeout):
            self.assertEqual(args, ("sessions",))
            return "[?] not-mapped | Hardware: A100 | Shape: unknown"

        with self.assertRaises(Error) as problem:
            cloud._cleanup(mock_sessions, "jx-" + "2" * 16, False)
        self.assertEqual(problem.exception.code, "cleanup_unknown")

    def test_lost_instance_distinct_from_clean_stop(self):
        def mock_session(*args, timeout):
            if args[0] == "stop":
                raise Error("expired session", "cloud_cli")
            return "[colab] No active sessions found on server."

        name = "jx-" + "f" * 16
        self.assertEqual(cloud._cleanup(mock_session, name, True), "no_longer_listed")
        self.assertEqual(cloud._cleanup(mock_session, name, False), "allocation_not_found")
        self.assertEqual(cloud._delivery_summary({"report": {"status": "complete"}}), "drive_only")
        self.assertEqual(
            cloud._delivery_summary(
                {"report": {"status": "complete"}, "download": {"status": "receiving"}}
            ),
            "partial",
        )
