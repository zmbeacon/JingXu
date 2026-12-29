"""Validate a candidate in an isolated Windows-compatible path without a network."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile


def command(cwd, *args, ok=True, stdin=None):
    r = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", *map(str, args)],
        cwd=cwd,
        capture_output=True,
        encoding="utf8",
        timeout=600,
        env={**os.environ, "JINGXU_OFFLINE": "1", "PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1"},
        input=stdin,
    )
    if ok != (r.returncode == 0):
        raise RuntimeError(f"{args}: {r.returncode}\n{r.stdout[-300:]}\n{r.stderr[-2000:]}")
    return r


def main(path):
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="镜序 交付 # ") as temp_name:
        tmp = Path(temp_name)
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            entries = archive.namelist()
            assert len(entries) == len({name.casefold() for name in entries})
            assert all(name.startswith(path.stem + "/") and "\\" not in name for name in entries)
            for p in entries:
                assert (tmp / p).resolve().is_relative_to(tmp)
                assert not re.search(
                    r"(/\.env|/\.git/|/__pycache__/|\.pyc$|\.safetensors$|\.mp4$|\.exe$)", p, re.I
                )
            record = json.loads(archive.read(path.stem + "/MANIFEST.json"))
            assert set(entries) == {path.stem + "/" + f for f in [*record["files"], "MANIFEST.json"]}
            assert record.get("validation") == "offline_only"
            assert path.stem == "JingXu-" + record["version"]
            for name, digest in record["files"].items():
                assert hashlib.sha256(archive.read(path.stem + "/" + name)).hexdigest() == digest
            archive.extractall(tmp)
        root = tmp / path.stem
        workspace = tmp / "视频工作区"
        workspace.mkdir()
        cli = workspace / ".agents" / "skills" / "jingxu" / "scripts" / "jingxu.py"
        print(command(root, "install.py").stdout.strip())
        print(command(root, "install.py", "--workspace", workspace).stdout.strip())
        print(command(root, "install.py", "--workspace", workspace).stdout.strip())
        print(command(workspace, cli, "--version").stdout.strip())
        result = json.loads(command(workspace, cli, "doctor", "--test-media").stdout)
        assert result["offline_lock"] and result["cloud_checked"] is False
        assert result["local_test"]["passed"] and result["version"] == record["version"]
        command(workspace, cli, "init", "film")
        preview = json.loads(command(workspace, cli, "cloud", "film/project.json").stdout)
        assert preview["contacted"] is False
        data = json.loads(command(workspace, cli, "plan", "film/project.json", "--save").stdout)
        assert data["frames"] == 1440 and data["count"] == 5
        assert all(
            Path(data[name]).is_file() for name in ("page", "plan_path", "forecast_file", "batch_csv")
        )
        command(workspace, cli, "init", "long", "--template", "coast30")
        plan = json.loads(
            command(
                workspace, cli, "plan", "long/project.json", "--save", "--max-cu", "8", "--short"
            ).stdout
        )
        assert plan["frames"] == 43200 and plan["count"] == 150 and plan["forecast"]["batch_count"] == 22
        assert not plan["warnings"] and not plan["suggestions"]
        print("workspace CLI OK", data["frames"])
        result = command(root, "demo.py")
        print("demo OK", result.stdout.strip().splitlines()[-2:])
        if os.name == "nt":
            second = subprocess.run(
                [os.environ["ComSpec"], "/d", "/c", "Start-Offline.cmd"],
                cwd=root,
                input="\r\n",
                text=True,
                encoding="utf8",
                errors="replace",
                capture_output=True,
                timeout=180,
                env={**os.environ, "JINGXU_OFFLINE": "1", "JINGXU_NO_BROWSER": "1", "PYTHONUTF8": "1"},
            )
            assert second.returncode == 0 and "复用 5 段" in second.stdout, (
                second.stdout[-600:],
                second.stderr[-300:],
            )
            print("Native Windows launcher OK (open browser disabled)")
        status = json.loads(
            command(root, cli, "status", "offline-example/project.json", "--kind", "rehearsal").stdout
        )
        assert status["status"] == "complete" and not status["model_generated"]
        out = tmp / "成片交付"
        result = json.loads(
            command(
                root,
                cli,
                "export",
                "offline-example/project.json",
                "--review-from",
                "rehearsal",
                "--to",
                out,
            ).stdout
        )
        assert result["status"] == "verified" and Path(result["feedback"]).is_file()
        verified = json.loads(command(workspace, cli, "check-bundle", out).stdout)
        assert verified["files"] == 7 and not verified["extra_files"]
        print("Checked portable offline handoff", verified["bytes"])
        print(command(root, "-m", "unittest", "discover", "-s", "tests", "-v").stderr[-100:])
        (cli.parent.parent / "SKILL.md").write_text("earlier", encoding="utf8")
        command(root, "install.py", "--workspace", workspace, ok=False)
        command(root, "install.py", "--workspace", workspace, "--upgrade")
        assert len(list((workspace / ".agents" / "jingxu-backups").glob("*/SKILL.md"))) == 1
        assert (cli.parent.parent / "SKILL.md").read_bytes() == (
            root / "jingxu" / "SKILL.md"
        ).read_bytes()
        (root / "jingxu" / "scripts" / "jingxu.py").write_text("tamper", encoding="utf8")
        command(root, "install.py", ok=False)
        print("verification / backup / refusal to overwrite / tamper test OK")
    print("PASS", path.name, checksum)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
