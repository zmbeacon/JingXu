"""Offline-only test support. Neither GPU credentials nor a network are required."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
RELEASE = Path(__file__).resolve().parents[1]
SKILL = RELEASE / "jingxu"
CLI = SKILL / "scripts" / "jingxu.py"
EXAMPLE = SKILL / "assets" / "letter.json"
sys.path.insert(0, str(CLI.parent))


sys.path.insert(0, str(RELEASE / "tools"))
from offline_guard import offline_audit

sys.path.pop(0)
sys.addaudithook(offline_audit)


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="JX case 中文 # ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.doc = self.root / "project.json"
        self.spec = json.loads(EXAMPLE.read_text(encoding="utf8"))
        self.small()
        self.save()

    def small(self):
        self.spec["scenes"] = self.spec["scenes"][:2]
        for s in self.spec["scenes"]:
            s["seconds"] = 5
        self.spec["seconds"] = 10

    def save(self):
        self.doc.write_text(json.dumps(self.spec, ensure_ascii=False), encoding="utf-8")

    def fake_png(self, rel="refs/灯塔.png"):
        import base64

        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
            )
        )
        return rel
