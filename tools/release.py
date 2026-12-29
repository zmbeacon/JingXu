"""Reproducibly assemble a source-included ZIP. Publishing is local and append-only."""

from __future__ import annotations

import sys
import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from datetime import datetime, timezone
from io import BytesIO

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jingxu" / "scripts"))
from jx import VERSION


def sha(data):
    return hashlib.sha256(data).hexdigest()


def select():
    paths = [ROOT / f for f in ("install.py", "demo.py", "Start-Offline.cmd", "README.md", "NOTICE.md")]
    suffixes = {".json", ".py", ".yaml", ".md", ".svg", ".css", ".js", ".html", ".txt", ".png"}
    for folder in ("jingxu", "tests", "design", "reports", "tools"):
        base = ROOT / folder
        for p in base.rglob("*"):
            rel = p.relative_to(base)
            if any(k.startswith(".") or k == "__pycache__" for k in rel.parts):
                continue
            if p.suffix.lower() not in suffixes or not p.is_file():
                continue
            if p.is_symlink() or not p.resolve().is_relative_to(base.resolve()):
                raise RuntimeError(f"unsafe release entry {p}")
            paths.append(p)
    return sorted(set(paths))


def assemble():
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-preview\.[0-9]+)?", VERSION):
        raise ValueError("invalid version")
    package = {}
    for p in select():
        data = p.read_bytes()
        if p.suffix == ".cmd":
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        name = p.relative_to(ROOT).as_posix()
        if len(data) > 5 * 1024**2:
            raise ValueError(f"oversize file {name}")
        package[name] = data
    assert f"design/{VERSION}.md" in package
    assert f"reports/{VERSION}.md" in package
    manifest = {
        "version": VERSION,
        "name": "JingXu",
        "validation": "offline_only",
        "files": {k: sha(v) for k, v in package.items()},
    }
    package["MANIFEST.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    out = BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(package.items()):
            entry = zipfile.ZipInfo(f"JingXu-{VERSION}/{name}", date_time=(2026, 12, 29, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return out.getvalue(), manifest


def write_once(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError(f"{path} 版本已封存，拒绝覆写。")
        return
    with path.open("xb") as f:
        f.write(data)


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", type=Path, required=True)
    ap.add_argument("--seal", type=Path, help="Publish only a reviewed byte-identical candidate")
    args = ap.parse_args()
    data, desc = assemble()
    file = f"JingXu-{VERSION}.zip"
    base = args.dest.resolve()
    if args.seal:
        if args.seal.read_bytes() != data:
            raise RuntimeError("Source changed since acceptance. Repeat release verification.")
        base = base / VERSION
    base.mkdir(parents=True, exist_ok=True)
    if args.seal:
        write_once(base / file, data)
        write_once(base / (file + ".sha256"), f"{sha(data)}  {file}\n".encode("ascii"))
        for folder in ("design", "reports"):
            write_once(base / f"{folder}-{VERSION}.md", (ROOT / folder / (VERSION + ".md")).read_bytes())
        record = base / "release.json"
        if not record.exists():
            write_once(
                record,
                (
                    json.dumps(
                        {
                            "version": VERSION,
                            "created_utc": datetime.now(timezone.utc).isoformat(),
                            "archive": file,
                            "sha256": sha(data),
                            "offline_only": True,
                            "file_count": len(desc["files"]) + 1,
                        },
                        indent=2,
                    )
                    + "\n"
                ).encode(),
            )
    else:
        (base / file).write_bytes(data)
    print(
        json.dumps(
            {
                "archive": str(base / file),
                "bytes": len(data),
                "sha256": sha(data),
                "entries": len(desc["files"]) + 1,
                "sealed": bool(args.seal),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    run()
