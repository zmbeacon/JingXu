"""Opt-in, VM-side model caching with no model library or automatic authentication.

Only a complete, pinned SHA-256 match can enter the engine's model directory.
A remote reader is injected, so the real caching path is testable with memory streams.
"""

from __future__ import annotations

import io
import os
import uuid
from pathlib import Path

from .chunks import receive_file, sha_ok
from .files import Error, exclusive, file_digest, require, under

WEIGHT_BLOCK = 128 * 1024 * 1024
READ_BLOCK = 4 * 1024 * 1024


class RangeReader:
    """Reuse the open stream for adjacent gaps. Explicitly account for a server ignoring Range."""

    def __init__(self, opener, size, checkpoint):
        self.opener = opener
        self.size = size
        self.checkpoint = checkpoint
        self.stream = None
        self.pos = 0
        self.wire = 0
        self.discarded = 0

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def open_at(self, start):
        self.close()
        self.checkpoint()
        self.stream = self.opener(start)
        headers = self.stream.headers
        status = self.stream.status
        require(
            headers.get("Content-Encoding", "identity").lower() == "identity",
            "模型源返回了不支持的传输编码。",
            "bad_range",
        )
        if status == 206:
            header = headers.get("Content-Range", "")
            expected = f"bytes {start}-{self.size - 1}/{self.size}"
            require(header == expected, "模型源的续传范围不符，已保留已验证分块。", "bad_range")
            self.pos = start
        elif status == 200:
            self.pos = 0
        else:
            raise Error("未能获得预期的模型文件。", "bad_range")
        length = headers.get("Content-Length")
        if length is not None:
            require(str(length) == str(self.size - self.pos), "模型源文件长度不符。", "bad_model")
        if self.pos < start:
            # Some servers do not implement byte ranges. Read the prefix once,
            # never append the start of a full response at a nonzero offset.
            self.skip(start - self.pos)

    def _read(self, n):
        self.checkpoint()
        data = self.stream.read(n)
        require(
            isinstance(data, bytes) and 0 < len(data) <= n,
            "模型传输中断，已保留完成的分块。",
            "incomplete_chunk",
        )
        self.wire += len(data)
        self.pos += len(data)
        return data

    def skip(self, size):
        while size:
            part = self._read(min(size, READ_BLOCK))
            self.discarded += len(part)
            size -= len(part)

    def read_at(self, start, count):
        require(
            0 <= start < self.size and 0 < count <= self.size - start, "模型块范围无效。", "bad_range"
        )
        if self.stream is None or start != self.pos:
            if self.stream and self.discarded and start > self.pos:
                self.skip(start - self.pos)
            else:
                self.open_at(start)
        result = io.BytesIO()
        while result.tell() < count:
            result.write(self._read(min(count - result.tell(), READ_BLOCK)))
        return result.getvalue()


def cache_model(dest, cached, size, digest, opener, checkpoint, progress, *, block_size=WEIGHT_BLOCK):
    """Stage verified ranges on Drive and mirror them on ephemeral storage for the current job."""
    dest = Path(dest)
    cached = Path(cached)
    require(sha_ok(digest), "模型文件摘要格式无效。", "bad_model")
    require(not dest.exists() and not dest.is_symlink(), "本次模型目录已有同名文件。", "bad_model")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cached.parent.mkdir(parents=True, exist_ok=True)
    temp = under(dest.parent, f".{uuid.uuid4().hex}.mirror")
    reader = RangeReader(opener, size, checkpoint)
    # Sequential access also prevents two requests in the same runtime from
    # changing the same journal. Drive mounts are not a distributed lock service.
    with exclusive(under(cached.parent, ".writers/" + digest[:24])):
        require(not cached.is_symlink(), "不接受外部缓存链接。", "unsafe_path")

        def record(done):
            progress(
                {
                    "bytes": size,
                    "saved_bytes": done["reused"] + done["received"],
                    "cache_reused_bytes": done["reused"],
                    "network_bytes": reader.wire,
                    "discarded_bytes": reader.discarded,
                }
            )

        try:
            with temp.open("xb") as local:

                def mirror(start, data):
                    checkpoint()
                    local.seek(start)
                    local.write(data)

                if cached.exists():
                    require(
                        cached.is_file() and cached.stat().st_size == size,
                        "现有云盘模型缓存大小异常，已保留待处理。",
                        "bad_model",
                    )
                    offset = 0
                    with cached.open("rb") as source:
                        for data in iter(lambda: source.read(READ_BLOCK), b""):
                            mirror(offset, data)
                            offset += len(data)
                            if offset % block_size == 0 or offset == size:
                                record({"reused": offset, "received": 0})
                    result = {"status": "verified", "size": size, "received": 0, "reused": size}
                else:
                    result = receive_file(
                        cached,
                        size,
                        digest,
                        reader.read_at,
                        block_size=block_size,
                        mirror=mirror,
                        progress=record,
                    )
                local.flush()
                os.fsync(local.fileno())
            checkpoint()
            require(
                temp.stat().st_size == size and file_digest(temp) == digest,
                "云盘模型与固定版本的校验不符，未交给生成服务。",
                "bad_model",
            )
            require(
                not dest.exists() and not dest.is_symlink(), "拒绝覆盖模型目录中的已有文件。", "bad_model"
            )
            os.replace(temp, dest)
            return dict(result, network_bytes=reader.wire, discarded_bytes=reader.discarded)
        finally:
            reader.close()
            temp.unlink(missing_ok=True)
