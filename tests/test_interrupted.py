"""Read-only diagnosis of an interrupted writer. These cases need no real VM."""

from pathlib import Path
import sys
import subprocess
from support import CLI, Workspace
from jx.files import Error, exclusive, file_digest, read, write, writer_idle
from jx.production import local_status, request_pause
from jx.plan import get_plan, project_dir


class Interrupted(Workspace):
    def setUp(self):
        super().setUp()
        plan = get_plan(self.doc)
        self.base = project_dir(self.doc, plan)
        self.rev = plan["revision"]
        self.info = {"run": "abc", "revision": self.rev, "status": "rendering", "new": 1}

    def test_probe_does_not_create_files(self):
        folder = self.base / "demo"
        self.assertFalse(writer_idle(folder))
        self.assertEqual(local_status(folder, "demo", self.rev)["status"], "empty")
        self.assertFalse(folder.exists())

    def test_only_an_idle_writer_is_an_interruption(self):
        folder = self.base / "rehearsal"
        receipt = folder / "latest.json"
        with exclusive(folder):
            write(receipt, self.info)
            stamp = file_digest(receipt)
            self.assertFalse(writer_idle(folder))
            self.assertEqual(local_status(folder, "rehearsal", self.rev), self.info)
        self.assertTrue(writer_idle(folder))
        status = local_status(folder, "rehearsal", self.rev)
        self.assertEqual(status["status"], "interrupted")
        self.assertEqual(status["last_phase"], "rendering")
        self.assertEqual(file_digest(receipt), stamp)
        self.assertEqual(status["new"], 1)
        with self.assertRaises(Error) as ex:
            request_pause(self.base, "rehearsal", self.rev)
        self.assertEqual(ex.exception.code, "not_active")
        self.assertFalse((folder / "pause.json").exists())
        for phase in ("paused", "failed", "complete"):
            prior = dict(self.info, status=phase)
            write(receipt, prior)
            self.assertEqual(local_status(folder, "rehearsal"), prior)

    def test_cloud_loss_is_not_proof_of_shutdown(self):
        folder = self.base / "cloud"
        entry = dict(
            self.info, job="jx-" + "1" * 16, status="uploading", session="allocated", released=False
        )
        with exclusive(folder):
            write(folder / "latest.json", entry)
            self.assertEqual(local_status(folder, "cloud", self.rev), entry)
        view = local_status(folder, "cloud", self.rev)
        self.assertEqual(view["status"], "unconfirmed")
        self.assertEqual(view["last_phase"], "uploading")
        self.assertFalse(view["released"])
        self.assertEqual(view["job"], entry["job"])
        self.assertEqual(read(folder / "latest.json"), entry)

    def test_child_exit_releases_writer_and_saved_shot_survives(self):
        code = """
import os, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from jx.plan import get_plan,project_dir
from jx.production import produce, Cards
sheet=Path(sys.argv[2])
plan=get_plan(sheet)
def stop_after_first(item):
    if item['status']=='recorded' and item['new']==1:
        os._exit(74)
produce(plan,project_dir(sheet,plan),Cards(plan),notify=stop_after_first)
"""
        child = subprocess.run(
            [sys.executable, "-B", "-c", code, CLI.parent, self.doc], timeout=60, capture_output=True
        )
        self.assertEqual(child.returncode, 74, child.stderr[-250:])
        state = local_status(self.base / "demo", "demo", self.rev)
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["last_phase"], "recorded")
        piece = Path(self.base / "demo" / state["completed"][0]["file"])
        old = file_digest(piece)
        from jx.production import produce, Cards

        plan = get_plan(self.doc)
        result = produce(plan, self.base, Cards(plan))
        self.assertEqual((result["new"], result["reused"]), (1, 1))
        self.assertEqual(file_digest(piece), old)
        self.assertEqual(local_status(self.base / "demo", "demo", self.rev)["status"], "complete")
