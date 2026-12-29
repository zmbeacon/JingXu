"""Local data boundaries, durable receipts and JSON encoding."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class Error(Exception):
    def __init__(self, message: str, code="invalid_input"):
        super().__init__(message)
        self.code = code


def require(ok, message, code="invalid_input"):
    if not ok:
        raise Error(message, code)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_id(value, label="编号"):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", value),
        f"{label}须为 1 至 48 位英文字母、数字、下划线或短横线，以字母或数字开头。",
    )
    require(
        not re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", value, re.I),
        f"{label}不能使用系统保留名。",
    )
    return value


def integer(value, low, high, field):
    require(type(value) is int and low <= value <= high, f"{field} 须为 {low} 至 {high} 的整数。")
    return value


def number(value, low, high, field):
    require(
        type(value) in (float, int) and low <= value <= high and math.isfinite(value),
        f"{field} 应在 {low} 和 {high} 之间。",
    )
    return float(value)


def string(value, field, limit=4000, allow_empty=False):
    require(
        isinstance(value, str)
        and len(value) <= limit
        and (value.strip() or allow_empty)
        and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value),
        f"{field} 需要有效文本，最长 {limit} 字符。",
    )
    return value.strip()


def known(data, allowed, item):
    require(isinstance(data, dict), f"{item} 必须是一个对象。")
    extra = set(data) - set(allowed)
    require(not extra, f"{item} 有未识别字段 {', '.join(sorted(extra))}，请检查拼写。")


def _distinct(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"JSON 字段重复 {key}。")
        obj[key] = value
    return obj


def read(path, limit=8_000_000):
    path = Path(path)
    require(path.is_file(), f"找不到文件 {path}。", "missing_file")
    require(path.stat().st_size <= limit, f"文件过大 {path.name}。")
    try:
        return json.loads(
            path.read_text(encoding="utf-8-sig"),
            object_pairs_hook=_distinct,
            parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)),
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Error(f"请修正 {path.name} 的 JSON 格式或 UTF-8 编码。{exc}") from exc


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def fingerprint(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def file_digest(path):
    hasher = hashlib.sha256()
    with Path(path).open("rb") as src:
        for block in iter(lambda: src.read(2**20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def under(root, name):
    """Reject escape via links, junctions or Windows drive/path syntax."""
    root = Path(root).resolve()
    path = root / name
    require(path.resolve().is_relative_to(root), "访问范围超出项目目录。", "unsafe_path")
    return path


def asset(root, name, kind="素材"):
    name = string(name, kind, 240)
    require(
        not re.search(r'[\\:*?"<>|\x00-\x1f]', name)
        and not any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in name.split("/")),
        f"{kind} 只能用项目内相对路径，各级目录用 / 分隔。",
        "unsafe_path",
    )
    require(not name.startswith("."), f"不能读取隐藏路径 {name}。", "unsafe_path")
    path = under(root, name)
    require(
        path.is_file() and path.stat().st_size > 0, f"{kind} 文件不存在或为空 {name}。", "missing_asset"
    )
    return path


def atomic_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:12]}.tmp")
    try:
        with tmp.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write(path, obj):
    atomic_bytes(
        path, (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    )


def writer_idle(root):
    """Only report an idle *local* writer when its existing lock can be probed.

    A closed writer leaves the single byte behind. Windows byte-range locks
    block ordinary reads. POSIX locks are advisory and require a shared probe.
    No lock file is created, truncated or unlinked during a status query.
    """
    path = under(root, "writer.lock")
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb", buffering=0) as lock:
            if os.name == "nt":
                return lock.read(1) == b"1"
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return lock.read(1) == b"1"
    except OSError:
        return False


@contextmanager
def exclusive(root):
    """Process-owned OS lock. Releasing a dead process leaves no stale token."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = under(root, "writer.lock")
    with path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"1")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Error("已有进程正在写入这个项目。请先查看进度。", "busy") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)
