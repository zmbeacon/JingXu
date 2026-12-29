from pathlib import Path
import shutil
import subprocess
import unittest

from support import Workspace, EXAMPLE, RELEASE
from jx import cloud, media, screening
from jx.files import Error, read, write, file_digest
from jx.plan import compile_plan, get_plan, cautions, estimate, project_dir
from jx.production import produce, latest, request_pause, Cards, Clips
from jx.revisions import propose


class EditingTests(Workspace):
    def test_status_selects_requested_cut(self):
        old = get_plan(self.doc)
        folder = project_dir(self.doc, old)
        initial = produce(old, folder, Cards(old))
        change = propose(self.doc, shots=["enter-001"], prompt="改成近景。", write_changes=True)
        new = get_plan(change["manifest"])
        current = produce(new, folder, Cards(new))
        self.assertNotEqual(initial["revision"], current["revision"])
        self.assertEqual(latest(folder / "demo", old["revision"]), initial)
        self.assertEqual(latest(folder / "demo", new["revision"]), current)
        self.assertEqual(latest(folder / "demo", "abcdef01234567890123")["status"], "empty")
        self.assertRaises(Error, request_pause, folder, "demo", old["revision"])

    def test_legacy_revision_stable(self):
        data = read(EXAMPLE)
        data["schema"] = 1
        self.assertEqual(compile_plan(data, self.root)["revision"], "ab64ff803295bb89e6fb")

    def test_limit_chain_with_reference(self):
        self.spec["seconds"] = 72
        self.spec["scenes"] = [{"id": "a", "seconds": 72, "prompt": "run", "anchor": self.fake_png()}]
        plan = compile_plan(self.spec, self.root)
        self.assertEqual(
            [s["parent"] for s in plan["shots"]], [None, "a-001", "a-002", None, "a-004", "a-005"]
        )
        self.assertEqual(plan["shots"][3]["first"], "refs/灯塔.png")
        self.assertEqual(cautions(plan), [])
        self.spec["scenes"][0].pop("anchor")
        self.assertIn("anchor", cautions(compile_plan(self.spec, self.root))[0])

    def test_direct_and_dependency_scope(self):
        result = propose(EXAMPLE, shots=["door-001"])
        self.assertEqual(result["review_dependent"], ["enter-001"])
        self.assertEqual(result["preserved"], ["letter-001", "read-001", "sea-001"])
        self.assertFalse(result["changed"])
        self.assertFalse(result["contacted"])
        with self.assertRaises(Error):
            propose(EXAMPLE, shots=["bad"])

    def test_partial_review(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        state = produce(plan, base, Cards(plan), limit=1)
        self.assertEqual(state["status"], "paused")
        self.assertFalse(state["screening"]["complete"])
        brief = read(state["screening"]["data"])
        self.assertEqual(brief["readyCount"], 1)
        self.assertEqual(brief["readyFrames"], 120)
        self.assertFalse(brief["shots"][1]["ready"])
        self.assertEqual(brief["cues"][-1]["end"], 120)
        self.assertEqual(media.probe(state["screening"]["video"])["frames"], 120)
        self.assertTrue(Path(state["screening"]["video"]).with_suffix(".srt").exists())
        state2 = produce(plan, base, Cards(plan))
        self.assertEqual((state2["new"], state2["reused"]), (1, 1))
        self.assertTrue(Path(state["screening"]["video"]).exists())
        self.assertNotEqual(state["screening"]["id"], state2["screening"]["id"])

    def test_pause_exact_run(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)

        def event(row):
            if row["status"] == "recorded" and row["new"] == 1:
                request_pause(base, "demo")

        state = produce(plan, base, Cards(plan), notify=event)
        self.assertEqual(state["status"], "paused")
        with self.assertRaises(Error):
            request_pause(base, "demo")
        state2 = produce(plan, base, Cards(plan))
        self.assertEqual(state2["status"], "complete")
        self.assertNotEqual(state2["run"], state["run"])

    def test_revise_from_opinions(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        state = produce(plan, base, Cards(plan))
        screen = read(state["screening"]["data"])
        decision = {x: screen[x] for x in ("project", "revision", "kind", "id")}
        decision.update(
            format="jingxu.review/1",
            decisions=[
                {"id": entry["id"], "key": entry["key"], "verdict": verdict, "note": "保留动作"}
                for entry, verdict in zip(screen["shots"], ("retake", "pass"))
            ],
        )
        doc = self.root / "意见.json"
        write(doc, decision)
        preview = propose(self.doc, review=doc)
        self.assertEqual(preview["approved_but_dependent"], ["enter-001"])
        self.assertEqual(preview["direct"], ["door-001"])
        self.assertFalse(list(self.root.glob("cut-*.json")))
        orig = file_digest(self.doc)
        new = propose(self.doc, review=doc, write_changes=True)
        self.assertEqual(new["to"], preview["to"])
        self.assertEqual(file_digest(self.doc), orig)
        newer = get_plan(Path(new["manifest"]))
        self.assertNotEqual(plan["shots"][0]["seed"], newer["shots"][0]["seed"])
        with self.assertRaises(Error):
            propose(new["manifest"], review=doc)
        decision["decisions"][1]["key"] = "0" * 24
        write(doc, decision)
        with self.assertRaises(Error):
            propose(self.doc, review=doc)

    @unittest.skipUnless(shutil.which("node"), "Node.js is optional for the UI serialization test")
    def test_no_browser_export_roundtrip(self):
        plan = get_plan(self.doc)
        base = project_dir(self.doc, plan)
        state = produce(plan, base, Cards(plan))
        handover = self.root / "revisions.json"
        subprocess.run(
            ["node", RELEASE / "tests" / "review_contract.js", state["screening"]["data"], handover],
            check=True,
            capture_output=True,
            timeout=30,
        )
        proposal = propose(self.doc, review=handover)
        self.assertEqual(proposal["direct"], ["enter-001"])
        self.assertEqual(proposal["preserved"], ["door-001"])
        self.assertIn("重拍意见", proposal["opinions"]["enter-001"]["note"])

    def test_untrusted_text_not_markup(self):
        body = screening.render_page({"x": "</script><iframe src=https://example.invalid>"})
        self.assertNotIn(b"</script><iframe", body)
        self.assertIn(b"\\u003c", body)
        self.assertNotIn(b"__JINGXU_DATA__", body)
        self.assertNotIn(b"__JX_SMALL_VIDEO__", body)

    def test_legacy_media_and_new_media(self):
        old = self.root / "legacy.mov"
        current = self.root / "current.mov"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=224x128:rate=24:duration=4",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=if(lt(mod(t\\,1)\\,0.04)\\,0.035*sin(2*PI*670*t)\\,0):s=48000:d=4",
            "-c:v",
            "libx264",
            "-bf",
            "0",
            "-video_track_timescale",
            "24000",
            "-c:a",
            "pcm_s16le",
            "-ac",
            "2",
            old,
        )
        digest = file_digest(old)
        media.normalize(old, current, 96, (224, 128))
        self.assertEqual(media.probe(current)["audio"], "alac")

        def raw(path):
            return media.ffmpeg("-i", path, "-map", "0:a", "-f", "s16le", "-")

        self.assertEqual(raw(old), raw(current))
        stats = media.assemble([old, current, old, current], [96] * 4, self.root / "mix.mp4", (224, 128))
        self.assertEqual(stats["frames"], 384)
        self.assertEqual(digest, file_digest(old))

    def test_edited_segments_from_one_file(self):
        src = self.root / "同一片源.mp4"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=160x90:d=5:r=24",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x90:d=5:r=24",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=if(lt(t\\,5)\\,0\\,0.05*sin(2*PI*800*t)):s=48000:d=10",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-pix_fmt",
            "yuv420p",
            src,
        )
        for sc, n in zip(self.spec["scenes"], [5, 0]):
            sc.update(source=src.name, source_in=n, join="cut")
        self.save()
        plan = get_plan(self.doc)
        self.assertEqual(estimate(plan)["estimated_cu"], 0)
        self.assertRaises(Error, cloud.preview, plan)
        res = produce(plan, self.root, Clips(plan, base=self.root))
        self.assertEqual(res["media"]["frames"], 240)

        def pixel(t):
            return tuple(
                media.ffmpeg(
                    "-ss",
                    str(t),
                    "-i",
                    res["output"],
                    "-vf",
                    "scale=1:1",
                    "-frames:v",
                    "1",
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                )
            )

        b, r = pixel(1), pixel(6)
        self.assertTrue(b[2] > b[0] + 100 and r[0] > r[2] + 100, (b, r))

        def level(t):
            import array

            raw = media.ffmpeg(
                "-ss", str(t), "-i", res["output"], "-t", "0.2", "-map", "0:a", "-f", "s16le", "-"
            )
            samples = array.array("h", raw)
            return max(abs(x) for x in samples)

        self.assertGreater(level(1), 300)
        self.assertLess(level(7), 30)
        self.spec["scenes"][0]["source_in"] = 7
        self.save()
        with self.assertRaises(Error):
            Clips(get_plan(self.doc), base=self.root)

    def test_one_shot_number_new_edit(self):
        result = propose(self.doc, shots=["enter-001"], prompt="旧门被推开。", write_changes=True)
        other = get_plan(result["manifest"])
        self.assertTrue(other["shots"][1]["prompt"].endswith("旧门被推开。"))
        self.assertEqual(other["shots"][0], get_plan(self.doc)["shots"][0])
        again = propose(self.doc, shots=["enter-001"], prompt="旧门被推开。", write_changes=True)
        self.assertFalse(again["changed"])
