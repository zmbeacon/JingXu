"""An in-memory CLI simulator with explicit failure points. No Colab calls."""

from pathlib import Path
import json
import zipfile

from support import Workspace
from jx import cloud, worker
from jx.comfy import Engine, select_output
from jx.files import Error, read, write
from jx.graph import graph
from jx.plan import get_plan, project_dir


class FakeCLI:
    def __init__(self, *, fail="", balance=200, rate=6.73):
        self.steps = []
        self.mine = ""
        self.active = False
        self.failure, self.balance, self.rate = fail, balance, rate
        self.settings = None

    def __call__(self, *args, timeout):
        assert timeout > 0
        cmd = args[0]
        self.steps.append(args)
        if cmd == self.failure and cmd != "new":
            raise Error("Injected for testing", "injected")
        if cmd == "usage":
            rate = self.rate if self.active else 0
            return (
                f"Current balance: {self.balance} compute units\nUsage rate: {rate}/hr\n"
                f"Active assignments: {1 + int(self.active)}\n"
            )
        if cmd == "sessions":
            if self.failure == "garbage":
                return "unrecognised format"
            result = "[family] family-id | Hardware: T4 | Shape: std | Variant: GPU\n"
            return result + (
                f"[{self.mine}] gpuid | Hardware: A100 | Shape: high | Variant: GPU"
                if self.active
                else ""
            )
        if cmd == "new":
            assert args[3:] == ("--gpu", "A100", "--high-mem")
            self.mine = args[2]
            self.active = self.failure != "noalloc"
            if self.failure in ("new", "noalloc"):
                raise Error("ambiguous", "cloud_timeout")
            return "ok"
        assert args[1:3] == ("-s", self.mine), "Wrong runtime targeted"
        if cmd == "stop":
            assert self.mine and self.active
            self.active = False
        elif cmd == "upload":
            with zipfile.ZipFile(args[3]) as z:
                self.settings = json.loads(z.read("input/settings.json"))
                assert self.settings["job"] == self.mine
                assert self.settings["cache"] is False
        elif cmd == "exec":
            content = Path(args[4]).read_text(encoding="utf-8")
            compile(content, "launcher.py", "exec")
            assert self.mine in content and "观测站" not in content and "127.0.0.1" not in content
        elif cmd == "download":
            if args[3].endswith(".json"):
                write(
                    args[4],
                    {
                        "job": self.mine,
                        "revision": self.settings["revision"],
                        "status": "complete",
                        "output_bytes": 64 * 1024**2,
                        "output": "/content/drive/MyDrive/JingXu/letter/h3/exports/film-000.mp4",
                    },
                )
            else:
                raise AssertionError("oversize file should stay in Drive")
        else:
            assert cmd == "drivemount"
        return "ok"


class CloudTests(Workspace):
    def invoke(self, fake, **opts):
        flags = dict(execute=True, allow_drive=True, accept_h3=True, max_cu=8, fetch=True, client=fake)
        settings = dict(flags, **opts)
        plan = get_plan(self.doc)
        first = cloud.run(self.doc, plan, **dict(settings, execute=False))
        settings.setdefault("confirm", first["approval_id"])
        return cloud.run(self.doc, plan, **settings)

    def test_zero_contact_and_gates(self):
        fake = FakeCLI()
        self.assertFalse(self.invoke(fake, execute=False)["contacted"])
        for opts in [
            {"accept_h3": False},
            {"allow_drive": False},
            {"max_cu": None},
            {"max_cu": float("inf")},
            {"max_cu": -1},
            {"minutes": 0},
            {"limit": 0},
        ]:
            with self.assertRaises(Error):
                self.invoke(fake, **opts)
        self.assertEqual(fake.steps, [])
        with self.assertRaises(Error) as ctx:
            self.invoke(None)
        self.assertEqual(ctx.exception.code, "offline")

    def test_low_funds_never_allocates(self):
        fake = FakeCLI(balance=1)
        with self.assertRaises(Error):
            self.invoke(fake)
        self.assertEqual(fake.steps, [("usage",)])

    def test_account_charge_unknown_stops(self):
        fake = FakeCLI(rate=0)
        with self.assertRaises(Error):
            self.invoke(fake)
        self.assertFalse(fake.active)
        self.assertEqual(fake.steps[-2], ("stop", "-s", fake.mine))

    def test_own_instance_and_fetch_limit(self):
        fake = FakeCLI()
        result = self.invoke(fake)
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["released"])
        self.assertEqual(
            [a[0] for a in fake.steps],
            ["usage", "new", "usage", "drivemount", "upload", "exec", "download", "stop", "sessions"],
        )
        self.assertNotIn("local", result)
        self.assertNotIn("family", json.dumps(result))

    def test_cleanup_after_any_failure(self):
        for failure in ("new", "noalloc", "upload", "exec", "drivemount", "download"):
            fake = FakeCLI(fail=failure)
            with self.subTest(failure=failure), self.assertRaises(Error):
                self.invoke(fake)
            self.assertFalse(fake.active)
            self.assertLessEqual(sum(a[0] == "exec" for a in fake.steps), 1)
            self.assertEqual(sum(a[0] == "stop" for a in fake.steps), 0 if failure == "noalloc" else 1)

    def test_release_not_verified_blocks_duplicate(self):
        fake = FakeCLI(fail="stop")
        with self.assertRaises(Error) as ctx:
            self.invoke(fake)
        self.assertEqual(ctx.exception.code, "cleanup_unknown")
        path = project_dir(self.doc, get_plan(self.doc)) / "cloud" / "latest.json"
        self.assertFalse(read(path)["released"])
        with self.assertRaises(Error) as ctx:
            self.invoke(fake)
        self.assertEqual(ctx.exception.code, "active_previous")
        self.assertEqual(sum(x[0] == "new" for x in fake.steps), 1)

    def test_malformed_usage(self):
        with self.assertRaises(Error):
            cloud.usage("Unknown balance. No charge information")
        with self.assertRaises(Error):
            cloud.usage("Current balance: 12\nUsage rate: -1\nActive assignments: 1")

    def test_package_round_trip(self):
        secret = self.root / ".env"
        secret.write_text("DO-NOT-SEND", encoding="utf8")
        self.spec["scenes"][0]["refs"] = [self.fake_png()]
        self.save()
        plan = get_plan(self.doc)
        path = self.root / "job.pyz"
        cloud.package(path, self.doc, plan, "jx-" + "a" * 16, 2, False)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertTrue(
                all(k.startswith(("jx/", "input/")) or k == "__main__.py" for k in z.namelist())
            )
            self.assertFalse(any(b"DO-NOT-SEND" in z.read(k) for k in z.namelist()))
            for f in z.namelist():
                if f.endswith(".py"):
                    compile(z.read(f), f, "exec")
        remote, cfg = worker.unpack_job(path, self.root / "second folder")
        self.assertEqual(remote, plan)
        self.assertEqual(cfg["limit"], 2)

    def test_fake_engine_and_invalid_output(self):
        plan = get_plan(self.doc)
        payload = graph(plan["shots"][0], plan["canvas"], {}, "abc")
        e = Engine(self.root, Path("noop"), self.root, 10**12)
        e.output.mkdir()
        p = e.output / "abc_001.mp4"
        p.write_bytes(b"test")
        e.catalog = {n["class_type"]: {} for n in payload.values()}

        class Memory:
            def request(self, route, body=None, **opts):
                if route == "/prompt":
                    self.id = body["prompt_id"]
                    return {"prompt_id": self.id}
                assert route == "/history/" + self.id
                return {
                    self.id: {"outputs": {"save": {"images": [{"filename": p.name, "type": "output"}]}}}
                }

        e.api = Memory()
        self.assertEqual(e.execute(payload, "abc"), p)
        for record in [
            {"outputs": {"save": {"images": [{"filename": "../abc_001.mp4"}]}}},
            {"outputs": {"save": {"images": [{"filename": "abc_001.mp4", "subfolder": ".."}]}}},
            {"status": {"status_str": "error"}},
            {"outputs": {}},
        ]:
            with self.assertRaises(Error):
                select_output(record, e.output, "abc")

    def test_post_never_resent(self):
        plan = get_plan(self.doc)
        payload = graph(plan["shots"][0], plan["canvas"], {}, "abc")
        e = Engine(self.root, Path("noop"), self.root, 10**12)
        e.catalog = {n["class_type"]: {} for n in payload.values()}

        class Failed:
            posts = 0

            def request(self, *args, **kwargs):
                self.posts += 1
                raise Error("unknown", "comfy_unconfirmed")

        e.api = Failed()
        with self.assertRaises(Error):
            e.execute(payload, "abc")
        self.assertEqual(e.api.posts, 1)
