"""Validate a candidate in an isolated Windows-compatible path without a network."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def command(cwd,*args,ok=True,stdin=None):
    r=subprocess.run([sys.executable,"-B","-X","utf8",*map(str,args)],cwd=cwd,
                     capture_output=True,encoding="utf8",timeout=600,
                     env={**os.environ,"JINGXU_OFFLINE":"1","PYTHONUTF8":"1","PYTHONNOUSERSITE":"1"},
                     input=stdin)
    if ok != (r.returncode==0):
        raise RuntimeError(f"{args}: {r.returncode}\n{r.stdout[-300:]}\n{r.stderr[-2000:]}")
    return r


def main(path):
    checksum=hashlib.sha256(path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="镜序 交付 # ") as tmp:
        tmp=Path(tmp)
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            for p in archive.namelist():
                assert (tmp/p).resolve().is_relative_to(tmp)
            archive.extractall(tmp)
        root=tmp/path.stem
        workspace=tmp/"视频工作区"
        workspace.mkdir()
        cli=workspace/".agents"/"skills"/"jingxu"/"scripts"/"jingxu.py"
        print(command(root,"install.py").stdout.strip())
        print(command(root,"install.py","--workspace",workspace).stdout.strip())
        print(command(root,"install.py","--workspace",workspace).stdout.strip())
        print(command(workspace,cli,"--version").stdout.strip())
        result=json.loads(command(workspace,cli,"doctor").stdout)
        assert result["offline_lock"] and result["cloud_checked"] is False
        command(workspace,cli,"init","film")
        preview=json.loads(command(workspace,cli,"cloud","film/project.json").stdout)
        assert preview["contacted"] is False
        data=json.loads(command(workspace,cli,"plan","film/project.json","--save").stdout)
        assert data["frames"]==1440 and data["count"]==5
        print("workspace CLI OK",data["frames"])
        result=command(root,"demo.py")
        print("demo OK",result.stdout.strip().splitlines()[-2:])
        print(command(root,"-m","unittest","discover","-s","tests","-v").stderr[-100:])
        (cli.parent.parent/"SKILL.md").write_text("earlier",encoding="utf8")
        command(root,"install.py","--workspace",workspace,ok=False)
        command(root,"install.py","--workspace",workspace,"--upgrade")
        assert len(list((workspace/".agents"/"jingxu-backups").glob("*/SKILL.md")))==1
        assert (cli.parent.parent/"SKILL.md").read_bytes()==(root/"jingxu"/"SKILL.md").read_bytes()
        (root/"jingxu"/"scripts"/"jingxu.py").write_text("tamper",encoding="utf8")
        command(root,"install.py",ok=False)
        print("verification / backup / refusal to overwrite / tamper test OK")
    print("PASS",path.name,checksum)


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
