"""Low-storage review. A stills sheet must not count as a motion or sound approval."""

import json
from pathlib import Path
import shutil
import subprocess
import time
import unittest

from support import Workspace, RELEASE
from jx import cloud, delivery, observer, screening
from jx.files import Error, read, write, file_digest
from jx.plan import get_plan, project_dir
from jx.production import Cards, produce
from jx.revisions import propose


class Stills(Workspace):
    def fallback(self, explicit):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        root = base / "cloud"
        source = self.root / "screening.json"
        job = "jx-" + "1" * 16
        rid = "a" * 24
        size = 10 if explicit else 100 * 1024**2
        rec = {
            "kind": "h3",
            "id": rid,
            "revision": plan["revision"],
            "project": plan["project"],
            "readyCount": 2,
            "readyFrames": plan["frames"],
            "frames": plan["frames"],
            "title": plan["title"],
            "version": "test",
            "videoSHA256": "b" * 64,
            "videoBytes": size,
            "cues": plan["subtitles"],
            "aspect": "landscape",
            "shots": [dict(s, key="d" * 24, ready=True, thumb="/9j/2Q==") for s in plan["shots"]],
        }
        write(source, rec)
        info = {
            "id": rid,
            "data_bytes": source.stat().st_size,
            "data_sha256": file_digest(source),
            "bytes": size,
            "sha256": "b" * 64,
            "frames": plan["frames"],
        }
        calls = []

        def client(*args, timeout):
            self.assertEqual(args[0], "download")
            self.assertTrue(args[3].endswith("/screening.json"))
            calls.append(args[3])
            shutil.copyfile(source, args[-1])

        initial = {"rate": 6.73, "balance": 50, "active": 1}
        budget = observer.Budget(initial, 8, 30, time.monotonic())
        budget.sample(initial)
        state = {
            "job": job,
            "revision": plan["revision"],
            "report": {"screening": info, "status": "complete"},
        }
        delivery.deliver(client, self.root, root, budget, state, plan, local_mib=1, stills_only=explicit)
        self.assertEqual(state["review_mode"], "stills")
        self.assertEqual(cloud._delivery_summary(state), "stills_only")
        page = Path(state["review"])
        self.assertEqual(page.name, "stills.html")
        self.assertFalse((page.parent / "review.mp4").exists())
        self.assertIn('"stillsOnly":true', page.read_text(encoding="utf8"))
        self.assertEqual(len(calls), 1)
        write(root / "latest.json", state)
        self.assertEqual(screening.stills_page(base, plan, "cloud")["page"], str(page))

    def test_fallback_to_metadata(self):
        self.fallback(False)

    def test_explicit_stills_do_not_request_video(self):
        self.fallback(True)
        plan = get_plan(self.doc)
        self.assertNotEqual(
            cloud.preview(plan, max_cu=2)["approval_id"],
            cloud.preview(plan, max_cu=2, stills_only=True)["approval_id"],
        )
        with self.assertRaises(Error):
            cloud.preview(plan, review_copy=False, stills_only=True)

    @unittest.skipUnless(shutil.which("node"), "Optional control contract needs Node.js")
    def test_stills_decisions_carry_scope(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        produce(plan, base, Cards(plan))
        result = screening.stills_page(base, plan, "demo")
        html = Path(result["page"]).read_text(encoding="utf8")
        self.assertIn('id="inlineMovie"></script>', html)
        data = json.loads(html.split('type="application/json" id="data">')[1].split("</script>")[0])
        copy = self.root / "record.json"
        write(copy, data)
        out = self.root / "opinion.json"
        r = subprocess.run(
            ["node", RELEASE / "tests" / "review_contract.js", copy, out], timeout=25, capture_output=True
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf8", "replace"))
        self.assertEqual(read(out)["scope"], "stills")
        revision = propose(self.doc, review=out)
        self.assertEqual(revision["review_scope"], "stills")
        self.assertEqual(revision["direct"], ["enter-001"])
