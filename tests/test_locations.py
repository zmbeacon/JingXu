"""Receipt portability and local media readiness. All paths belong to a temporary project."""

import shutil
from pathlib import Path
from unittest.mock import patch

from support import Workspace
from jx import readiness
from jx.finishing import finish, master_path
from jx.locations import localize
from jx.plan import get_plan, project_dir
from jx.production import Cards, produce


class Paths(Workspace):
    def test_project_move_and_mounted_paths(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        result = produce(plan, base, Cards(plan))
        f = finish(self.doc, plan, kind="demo")
        parent = self.root / "moved"
        parent.mkdir()
        shutil.copytree(self.root / ".jingxu", parent / ".jingxu")
        sheet = parent / "project.json"
        shutil.copyfile(self.doc, sheet)
        target = master_path(sheet, plan, kind="demo")
        self.assertTrue(target.is_relative_to(parent))
        current = master_path(sheet, plan, kind="finish")
        self.assertTrue(current.is_relative_to(parent))
        item = finish(sheet, plan, kind="demo")
        self.assertTrue(item["reused"])
        self.assertEqual(Path(item["output"]), current)
        self.assertNotEqual(str(current), f["output"])
        nextbase = project_dir(sheet, plan)
        localized = localize(nextbase, "demo", result)
        self.assertTrue(Path(localized["screening"]["index"]).is_relative_to(parent))
        self.assertEqual(Path(localized["output"]), target)
        self.assertIn("output", localized["relocated"])

    def test_wsl_syntax_does_not_change_remote_paths(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        suffix = "downloads/" + plan["revision"] + "/film-0123456789abcdef.mp4"
        local = base / "cloud" / suffix
        local.parent.mkdir(parents=True)
        local.write_bytes(b"fixture")
        record = {
            "status": "complete",
            "local": "/mnt/e/project/.jingxu/letter/cloud/" + suffix,
            "report": {
                "output": "/content/drive/MyDrive/JingXu/letter/h3/exports/film-0123456789abcdef.mp4"
            },
        }
        for prefix in ("/mnt/e/project/.jingxu/letter/cloud/", "C:\\studio\\.jingxu\\letter\\cloud\\"):
            raw = dict(record, local=prefix + suffix)
            result = localize(base, "cloud", raw)
            self.assertEqual(result["report"], record["report"])
            self.assertEqual(Path(result["local"]), local)
        for bad in ("../another.mp4", "D:/unrelated.mp4", "/mnt/e/other/cloud/" + suffix):
            data = localize(base, "cloud", dict(record, local=bad))
            self.assertIn("local", data["local_files_missing"])
        self.assertFalse("relocated" in record)

    def test_local_readiness(self):
        result = readiness.local_test()
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["frames"], 48)
        self.assertEqual(result["cut_images"], 2)
        self.assertFalse(result["contacted"])
        with patch.object(readiness, "capabilities", return_value={"missing": {"encoding": ["alac"]}}):
            failed = readiness.local_test()
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["problem"]["code"], "missing_media_features")
