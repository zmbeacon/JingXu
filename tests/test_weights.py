"""Memory-only range responses. The weight module never receives a URL or real model data."""

import hashlib
import io

from support import Workspace
from jx.files import Error, file_digest
from jx.weight_cache import cache_model


class Response(io.BytesIO):
    def __init__(self, body, start=0, cut=None, *, status=None, change=None):
        super().__init__(body[start:cut])
        self.status = status if status is not None else (206 if start else 200)
        self.headers = {"Content-Length": str(len(body) - start)}
        if self.status == 206:
            self.headers["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
        if change:
            self.headers.update(change)


class WeightTests(Workspace):
    def setUp(self):
        super().setUp()
        self.block = 8192
        self.data = bytes(range(253)) * 173 + b"end"
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.dest = self.root / "machine" / "engine" / "fixture.weights"
        self.cached = self.root / "simulated-drive" / "version" / "fixture.weights"
        self.progress = []
        self.requests = []

    def copy(self, opener, until=lambda: None):
        def open_recorded(start):
            self.requests.append(start)
            return opener(start)

        return cache_model(
            self.dest,
            self.cached,
            len(self.data),
            self.sha,
            open_recorded,
            until,
            self.progress.append,
            block_size=self.block,
        )

    def interrupt(self):
        with self.assertRaises(Error) as failure:
            self.copy(lambda start: Response(self.data, start, self.block * 2 + 117))
        self.assertEqual(failure.exception.code, "incomplete_chunk")
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.cached.exists())
        self.assertFalse(list(self.dest.parent.glob("*.mirror")))
        partial = next(self.cached.parent.rglob("*.part"))
        self.assertEqual(partial.stat().st_size, self.block * 2)
        self.assertEqual(self.requests, [0])
        return partial

    def test_disconnect_resumes_at_correct_byte(self):
        self.interrupt()
        copied = self.copy(lambda start: Response(self.data, start))
        self.assertEqual(self.requests, [0, 2 * self.block])
        self.assertEqual(copied["network_bytes"], len(self.data) - self.block * 2)
        self.assertEqual(copied["reused"], self.block * 2)
        self.assertEqual(file_digest(self.dest), self.sha)
        self.assertEqual(file_digest(self.cached), self.sha)
        self.assertEqual(self.progress[-1]["saved_bytes"], len(self.data))
        self.assertFalse(list(self.cached.parent.rglob("*.part")))

    def test_ignored_range_does_not_append_prefix(self):
        self.interrupt()
        info = self.copy(lambda start: Response(self.data))
        self.assertEqual(info["discarded_bytes"], self.block * 2)
        self.assertEqual(info["network_bytes"], len(self.data))
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_cached_full_is_verified_offline(self):
        self.cached.parent.mkdir(parents=True)
        self.cached.write_bytes(self.data)
        result = self.copy(lambda start: self.fail("unnecessary remote access"))
        self.assertFalse(self.requests)
        self.assertEqual(result["network_bytes"], 0)
        self.assertEqual(result["reused"], len(self.data))
        self.assertEqual(file_digest(self.dest), self.sha)

    def test_same_length_but_wrong_existing_cache_not_loaded(self):
        self.cached.parent.mkdir(parents=True)
        wrong = self.data[:-1] + b"!"
        self.cached.write_bytes(wrong)
        with self.assertRaises(Error) as problem:
            self.copy(lambda start: self.fail("unexpected network"))
        self.assertEqual(problem.exception.code, "bad_model")
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.cached.read_bytes(), wrong)

    def test_bad_range_keeps_reusable_prefix(self):
        self.interrupt()
        with self.assertRaises(Error) as issue:
            self.copy(lambda start: Response(self.data, start, change={"Content-Range": "bytes 7-10/15"}))
        self.assertEqual(issue.exception.code, "bad_range")
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.cached.exists())
        self.copy(lambda start: Response(self.data, start))
        self.assertEqual(self.requests, [0, 2 * self.block, 2 * self.block])

    def test_cache_gap_preserves_a_later_verified_block(self):
        part = self.interrupt()
        with part.open("r+b") as handle:
            handle.seek(120)
            handle.write(b"modified!")
        info = self.copy(lambda start: Response(self.data, start))
        self.assertEqual(info["reused"], self.block)
        self.assertEqual(info["network_bytes"], len(self.data) - self.block)
        self.assertEqual(file_digest(self.dest), self.sha)
        self.assertEqual(self.requests, [0, 0, 2 * self.block])

    def test_budget_cutoff_and_later_resume(self):
        def limit():
            if self.progress and self.progress[-1]["saved_bytes"] >= self.block:
                raise Error("budget fixture", "budget")

        with self.assertRaises(Error) as problem:
            self.copy(lambda start: Response(self.data, start), limit)
        self.assertEqual(problem.exception.code, "budget")
        later = self.copy(lambda start: Response(self.data, start))
        self.assertEqual(later["reused"], self.block)

    def test_bad_remote_content_cannot_become_a_model(self):
        with self.assertRaises(Error) as error:
            self.copy(lambda start: Response(b"?" * len(self.data), start))
        self.assertEqual(error.exception.code, "bad_delivery")
        self.assertFalse(self.dest.is_file())
        self.assertFalse(self.cached.is_file())
        info = self.copy(lambda start: Response(self.data, start))
        self.assertEqual(info["reused"], 0)
        self.assertEqual(file_digest(self.dest), self.sha)
