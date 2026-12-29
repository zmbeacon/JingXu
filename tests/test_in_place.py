"""Local only. A temporary folder represents a user-selected, fully synced MyDrive."""

from pathlib import Path
from support import Workspace
from jx import chunks, media
from jx.cli import dispatch, parser
from jx.files import Error, file_digest, read, write
from jx.plan import get_plan, project_dir


class InPlace(Workspace):
    def setUp(self):
        super().setUp()
        self.plan = get_plan(self.doc)
        self.base = project_dir(self.doc, self.plan)
        self.drive = self.root / "本机样例 副本"
        p = self.plan["project"]
        self.result = self.drive / "JingXu" / p / "h3" / "exports" / ("film-" + "5" * 16 + ".mp4")
        self.result.parent.mkdir(parents=True)
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=yellow:size=80x60:r=24:d=10",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=cl=stereo:r=48000:d=10",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            self.result,
        )
        job = "jx-" + "1" * 16
        path = "/content/drive/MyDrive/" + self.result.relative_to(self.drive).as_posix()
        digest = file_digest(self.result)
        self.record = {
            "status": "complete",
            "project": p,
            "revision": self.plan["revision"],
            "job": job,
            "output": path,
            "output_bytes": self.result.stat().st_size,
            "sha256": digest,
            "blocks": chunks.proof(self.result, digest),
        }
        self.receipt = self.drive / "JingXu" / p / "jobs" / (job + ".json")
        write(self.receipt, self.record)

    def invoke(self, *args):
        return dispatch(parser().parse_args([str(x) for x in args]))

    def take(self, *args):
        return self.invoke(
            "receive", self.doc, "--drive-root", self.drive, "--receipt", self.receipt, *args
        )

    def status(self):
        return self.invoke("status", self.doc, "--kind", "cloud")

    def test_in_place_is_read_only_and_requires_validated_media(self):
        before = {x: file_digest(x) for x in self.root.rglob("*") if x.is_file()}
        record = self.take("--verify-only")
        self.assertEqual(record["status"], "verified_in_place")
        self.assertFalse(record["contacted"])
        self.assertEqual(record["copied_bytes"], 0)
        self.assertEqual(record["media"]["frames"], 240)
        self.assertTrue(self.result.samefile(record["checked_source"]))
        by_file = self.invoke(
            "receive", self.doc, "--file", self.result, "--receipt", self.receipt, "--verify-only"
        )
        self.assertEqual(by_file, record)
        self.assertEqual(before, {x: file_digest(x) for x in self.root.rglob("*") if x.is_file()})
        self.assertFalse(self.base.exists())
        write(self.receipt, dict(self.record, blocks=["a" * 64]))
        with self.assertRaises(Error) as problem:
            self.take("--verify-only")
        self.assertEqual(problem.exception.code, "bad_delivery")

    def test_unrelated_or_wrong_drive_record_refused(self):
        for bad in (
            "/content/drive/MyDrive/JingXu/other/h3/exports/" + self.result.name,
            self.record["output"].replace("exports/", "exports/../exports/"),
            self.record["output"]
            .replace("exports/", "screenings/" + "2" * 24 + "/")
            .replace(self.result.name, "review.mp4"),
            self.result.name,
        ):
            write(self.receipt, dict(self.record, output=bad))
            with self.subTest(bad=bad), self.assertRaises(Error) as ex:
                self.take("--verify-only")
            self.assertEqual(ex.exception.code, "bad_delivery")
        self.assertFalse(self.base.exists())

    def test_copy_in_status_keeps_unconfirmed_session_separate(self):
        state = {
            "job": "jx-" + "9" * 16,
            "status": "unconfirmed",
            "released": False,
            "revision": "0" * 20,
        }
        last = self.base / "cloud" / "latest.json"
        write(last, state)
        ok = self.take()
        local = Path(ok["local"])
        data = self.status()
        self.assertEqual(data["other_unconfirmed_job"]["job"], state["job"])
        self.assertFalse(data["other_unconfirmed_job"]["released"])
        self.assertEqual(data["local_copy"]["status"], "present")
        self.assertEqual(data["local_copy"]["path"], str(local))
        self.assertEqual(data["local_copy"]["job"], self.record["job"])
        self.assertEqual(data["local_copy"]["sha256"], file_digest(local))
        local.write_bytes(b"short")
        self.assertEqual(self.status()["local_copy"]["status"], "changed_size")
        local.unlink()
        self.assertEqual(self.status()["local_copy"]["status"], "missing")
        write(local.parent / "local.json", {"project": "wrong"})
        self.assertEqual(self.status()["local_copy"]["status"], "invalid_receipt")
        self.assertEqual(read(last), state)
