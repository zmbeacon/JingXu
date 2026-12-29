"""Versioned block receipts. Reuse only verified ranges of a specific final object."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

from .files import Error, file_digest, integer, now, read, require, under, write

CHUNK_SIZE = 8 * 1024 * 1024


def proof(path, expected):
    """Create block identities beside the final identity, with bounded memory."""
    hashes = []
    whole = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for part in iter(lambda: stream.read(CHUNK_SIZE), b""):
            whole.update(part)
            hashes.append(hashlib.sha256(part).hexdigest())
    require(whole.hexdigest() == expected, "文件在生成回传记录时发生变化。", "changed_media")
    return hashes


def sha_ok(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def verify_index(size, digest, blocks, *, block_size=CHUNK_SIZE):
    integer(size, 1, 2**40, "文件字节")
    require(sha_ok(digest), "无效文件摘要。", "bad_delivery")
    integer(block_size, 1024, 256 * 1024 * 1024, "分块大小")
    count = (size + block_size - 1) // block_size
    if blocks is not None:
        require(
            isinstance(blocks, list) and len(blocks) == count and all(sha_ok(v) for v in blocks),
            "分块校验表与文件不匹配。",
            "bad_delivery",
        )
    return count


def reuse_ok(dest, size, digest):
    dest = Path(dest)
    require(not dest.is_symlink(), "不能通过文件链接保存回传内容。", "unsafe_path")
    if not dest.exists():
        return False
    require(
        dest.is_file() and dest.stat().st_size == size and file_digest(dest) == digest,
        "目标位置有内容不同的文件，已保留原件。",
        "delivery_conflict",
    )
    return True


def receive_file(
    dest, size, digest, reader, *, blocks=None, progress=None, block_size=CHUNK_SIZE, mirror=None
):
    """Write to a same-volume staging file. The caller holds the per-project writer lock.

    A completed range is flushed before the journal advances. Local and supplied
    digests are rechecked after a restart, including when the CLI job ID changed.
    """
    dest = Path(dest)
    count = verify_index(size, digest, blocks, block_size=block_size)
    if reuse_ok(dest, size, digest):
        return {"status": "verified", "size": size, "received": 0, "reused": size, "chunks": count}
    directory = under(dest.parent, ".transfer")
    require(not directory.is_symlink(), "传输目录不能是链接。", "unsafe_path")
    directory.mkdir(parents=True, exist_ok=True)
    # The full digest also appears inside the journal and is checked after any restart.
    stage = under(directory, digest[:32] + ".part")
    marker = under(directory, digest[:32] + ".json")
    header = {"schema": 1, "size": size, "sha256": digest, "chunk_bytes": block_size}
    for item in (stage, marker):
        require(
            not item.is_symlink()
            and (not item.exists() or (item.is_file() and item.stat().st_nlink == 1)),
            "中断记录位置存在链接或非普通文件。",
            "unsafe_path",
        )
    previous = {}
    if marker.is_file():
        journal = read(marker, limit=4 * 1024**2)
        require(
            isinstance(journal, dict)
            and all(journal.get(k) == v for k, v in header.items())
            and isinstance(journal.get("done"), dict),
            "中断记录无法对应本次文件，已保留待检查。",
            "bad_journal",
        )
        previous = journal["done"]
    else:
        require(not stage.exists(), "发现缺失回执的中断文件，已保留待检查。", "bad_journal")
        write(marker, dict(header, done={}, updated=now()))
    occupied = stage.stat().st_size if stage.is_file() else 0
    require(occupied <= size, "中断文件异常增大，已保留。", "bad_journal")
    require(
        shutil.disk_usage(directory).free > size - occupied + block_size + 64 * 1024**2,
        "本地可用空间不足，已保留中断进度。",
        "local_limit",
    )
    valid = {}
    reused = received = 0

    def report():
        if progress:
            progress(
                {
                    "size": size,
                    "received": received,
                    "reused": reused,
                    "chunks": count,
                    "verified_chunks": len(valid),
                }
            )

    with stage.open("r+b" if stage.is_file() else "x+b") as out:
        for index in range(count):
            start = index * block_size
            length = min(block_size, size - start)
            key = str(index)
            expected = blocks[index] if blocks is not None else previous.get(key)
            if not sha_ok(expected) or start + length > occupied:
                continue
            out.seek(start)
            prior = out.read(length)
            if hashlib.sha256(prior).hexdigest() == expected:
                valid[key] = expected
                reused += length
                if mirror:
                    mirror(start, prior)
                    report()
            del prior
        report()
        for index in range(count):
            key = str(index)
            if key in valid:
                continue
            start = index * block_size
            length = min(block_size, size - start)
            payload = reader(start, length)
            require(
                isinstance(payload, bytes) and len(payload) == length,
                "回传分块长度错误。",
                "incomplete_chunk",
            )
            part_hash = hashlib.sha256(payload).hexdigest()
            require(
                blocks is None or blocks[index] == part_hash, "分块内容不符，未替换原片。", "bad_chunk"
            )
            out.seek(start)
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
            valid[key] = part_hash
            received += length
            write(marker, dict(header, done=valid, updated=now()))
            if mirror:
                mirror(start, payload)
            del payload
            report()
    if stage.stat().st_size != size or file_digest(stage) != digest:
        # An older producer may have provided no per-block proof. Do not trust those blocks again.
        write(marker, dict(header, done={}, updated=now(), verification_failed=True))
        raise Error("整片回传校验不通过，已保留旧版。", "bad_delivery")
    require(
        not dest.exists() and not dest.is_symlink(), "保存位置已被其他文件占用。", "delivery_conflict"
    )
    os.replace(stage, dest)
    marker.unlink(missing_ok=True)
    return {"status": "verified", "size": size, "received": received, "reused": reused, "chunks": count}
