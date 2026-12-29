"""Install only this workspace skill. No networking, login or package manager."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from datetime import datetime

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def files(base):
    result = {}
    for path in base.rglob("*"):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
            raise ValueError("不跟随链接安装。")
        if path.is_file():
            result[path.relative_to(base).as_posix()] = digest(path)
    return result


def verify_package():
    index = ROOT / "MANIFEST.json"
    if not index.is_file():
        raise ValueError("找不到 MANIFEST.json。请使用完整解压的发行包。")
    doc = json.loads(index.read_text(encoding="utf8"))
    for rel, expected in doc["files"].items():
        path = ROOT / rel
        if (
            not path.resolve().is_relative_to(ROOT)
            or path.is_symlink()
            or not path.is_file()
            or digest(path) != expected
        ):
            raise ValueError("校验不通过，请重新解压发行包。文件 " + rel)
    expected = {k[len("jingxu/") :]: v for k, v in doc["files"].items() if k.startswith("jingxu/")}
    if not expected or expected != files(ROOT / "jingxu"):
        raise ValueError("技能目录有额外文件或缺文件，请用干净的发行包。")
    return doc


def install(workspace, update=False):
    workspace = Path(workspace).resolve()
    if not workspace.is_dir():
        raise ValueError("请先选择已存在的项目目录。")
    src = ROOT / "jingxu"
    target = workspace / ".agents" / "skills" / "jingxu"
    if (
        not target.resolve().is_relative_to(workspace)
        or target.resolve().is_relative_to(src)
        or ROOT.is_relative_to(target.resolve())
    ):
        raise ValueError("目标路径无效，不要在技能内部安装。")
    for path in (workspace / ".agents", target.parent, target):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("目标路径不能使用链接。")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.is_dir() and files(target) == files(src):
            return "当前目录已安装同一版本。", target, None
        if not target.is_dir() or not update:
            raise ValueError("已有不同内容。未覆盖。确需切换版本时用 --upgrade，旧目录会完整备份。")
    backup = None
    with tempfile.TemporaryDirectory(prefix="jx-install-", dir=workspace / ".agents") as t:
        stage = Path(t) / "jingxu"
        shutil.copytree(src, stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if files(stage) != files(src):
            raise ValueError("复制后校验失败，原有技能未动。")
        if target.exists():
            parent = workspace / ".agents" / "jingxu-backups"
            if parent.is_symlink() or not parent.resolve().is_relative_to(workspace):
                raise ValueError("备份目录异常，取消更新。")
            parent.mkdir(exist_ok=True)
            backup = parent / datetime.now().strftime("%Y%m%dT%H%M%S-%f")
            target.rename(backup)
        try:
            stage.rename(target)
        except BaseException:
            if backup and not target.exists():
                backup.rename(target)
            raise
    return "已在指定工作区安装镜序。重新打开工作区或新建会话以发现技能。", target, backup


def main():
    p = argparse.ArgumentParser(description="镜序离线安装器。默认只核对文件，不修改环境。")
    p.add_argument("--workspace", type=Path, help="指定安装位置，例如 D:/我的视频")
    p.add_argument(
        "--upgrade", action="store_true", help="切换版本并在 .agents/jingxu-backups 备份旧技能"
    )
    ns = p.parse_args()
    try:
        pkg = verify_package()
        print("镜序", pkg["version"], "发行文件校验通过。")
        if ns.workspace:
            message, folder, backup = install(ns.workspace, ns.upgrade)
            print(message, folder)
            if backup:
                print("旧版备份", backup)
        else:
            print("仅完成检查。指定 --workspace 和项目目录即可安装。")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
