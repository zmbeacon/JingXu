import math

from support import Workspace, EXAMPLE
from jx.files import Error, exclusive, read, safe_id, under
from jx.plan import aligned, split_lengths, get_plan, compile_plan, estimate, frame_number
from jx.graph import graph, files_for, check_nodes


class PlanTests(Workspace):
    def test_every_frame_count(self):
        for frames in range(24, 43201):
            parts = split_lengths(frames)
            if not sum(parts) == frames or not 0 < min(parts) <= max(parts) <= 360:
                self.fail(str((frames, parts)))
            if max(parts) - min(parts) > 1:
                self.fail("Unbalanced automatic split")
        for frames in range(24, 362):
            raw = aligned(frames)
            self.assertTrue(frames <= raw <= 362 and raw % 17 == 5)
        self.assertEqual([aligned(i * 24) for i in (4, 5, 10, 12, 15)], [124, 124, 243, 294, 362])

    def test_half_hour(self):
        self.spec["seconds"] = 1800
        self.spec["scenes"] = [{"id": "hall", "seconds": 1800, "prompt": "A slow walk"}]
        plan = compile_plan(self.spec, self.root)
        self.assertEqual(len(plan["shots"]), 150)
        self.assertEqual(sum(x["frames"] for x in plan["shots"]), 43200)
        self.assertTrue(
            all(x["trim_in"] + x["trim_out"] + x["frames"] == x["raw_frames"] for x in plan["shots"])
        )

    def test_example(self):
        example = get_plan(EXAMPLE)
        self.assertEqual(example["frames"], 1440)
        self.assertEqual([x["start"] for x in example["shots"]], [0, 288, 576, 816, 1152])
        self.assertEqual(example["shots"][0]["trim_out"], 0)
        self.assertEqual(example["shots"][1]["parent"], "door-001")
        self.assertEqual(estimate(example)["estimated_cu"], 4.91)
        self.assertEqual(
            estimate(example, unit_rate=1, sec_per_10=3600, setup_minutes=0)["estimated_hours"], 6.125
        )

    def test_invalid_numbers(self):
        for value in [True, 0, -1, 1801, None, math.inf, math.nan, 9.03]:
            with self.subTest(value=value), self.assertRaises(Error):
                frame_number(value, "seconds")
        with self.assertRaises(Error):
            estimate(get_plan(EXAMPLE), unit_rate=math.nan)

    def test_invalid_sheet(self):
        for modification in [
            {"id": "ENTER"},
            {"join": "continue"},
            {"seconds": 5.5},
            {"prompt": "  "},
            {"id": "../bad"},
            {"refs": "a.png"},
            {"last": "missing.jpg"},
            {"refs": ["x"] * 10},
            {"leaf": "unknown"},
            {"prompt": "<Picture 2> moves"},
            {"prompt": "<Video 1>"},
            {"seed": -1},
            {"seconds": False},
        ]:
            sc = dict(self.spec["scenes"][0], **modification)
            spec = dict(self.spec, scenes=[sc, self.spec["scenes"][1]])
            with self.subTest(modification=modification), self.assertRaises(Error):
                compile_plan(spec, self.root)

    def test_bad_input_paths(self):
        for value in [
            "x:notes",
            "../else.jpg",
            "C:/x",
            "//host/file",
            "file://url.png",
            ".private/test.png",
            "a/../../b",
            "a\\b",
            "/root/refs.png",
            "",
        ]:
            self.spec["scenes"][0]["first"] = value
            with self.subTest(value=value), self.assertRaises(Error):
                compile_plan(self.spec, self.root)
        for reserved in ("NuL", "com1", "con", "AUX", "Lpt6", "../"):
            with self.assertRaises(Error):
                safe_id(reserved)
        with self.assertRaises(Error):
            under(self.root, "../out.mp4")

    def test_detect_wrong_media(self):
        (self.root / "text.png").write_text("not an image", encoding="utf8")
        self.spec["scenes"][0]["first"] = "text.png"
        with self.assertRaises(Error):
            compile_plan(self.spec, self.root)

    def test_json_duplicate_key_and_utf8_bom(self):
        self.doc.write_bytes(b'\xef\xbb\xbf{"key":"ok"}')
        self.assertEqual(read(self.doc)["key"], "ok")
        for value in [b'{"x":0,"x":1}', b'{"x":NaN}', b"\x00\x01"]:
            self.doc.write_bytes(value)
            with self.assertRaises(Error):
                read(self.doc)

    def test_writer_lock(self):
        with exclusive(self.root), self.assertRaises(Error):
            with exclusive(self.root):
                self.fail("Lock was bypassed")
        with exclusive(self.root):
            self.assertTrue(True)

    def test_modes(self):
        image = self.fake_png()
        self.spec["scenes"][0].update(refs=[image], prompt="<Picture 1> turns around")
        self.spec["scenes"][1].update(last=image)
        plan = compile_plan(self.spec, self.root)
        self.assertEqual(set(files_for(plan)), {"fl", "ref", "image", "encoder", "sound"})
        ref = graph(plan["shots"][0], plan["canvas"], {"ref0": "input.png"}, "prefix")
        state = graph(
            plan["shots"][1], plan["canvas"], {"first": "prev.png", "last": "last.png"}, "prefix"
        )
        self.assertIn("ref_images.ref_image_0", ref["condition"]["inputs"])
        self.assertEqual(state["condition"]["inputs"]["first_frame"], ["load_first", 0])
        self.assertEqual(state["condition"]["inputs"]["last_frame"], ["load_last", 0])
        self.assertEqual(state["save"]["inputs"]["format.codec"], "auto")
        self.assertEqual(state["sample"]["inputs"]["latent_image"], ["condition", 1])
        self.assertEqual(state["combine"]["inputs"]["audio"], ["listen", 0])
        self.assertEqual(state["combine"]["inputs"]["fps"], 24)
        with self.assertRaises(Error):
            check_nodes({}, state)
        catalog = {node["class_type"]: {} for node in state.values()}
        catalog["CLIPLoader"] = {"input": {"required": {"type": [["other"]]}}}
        with self.assertRaises(Error):
            check_nodes(catalog, state)
        with self.assertRaises(Error):
            graph(
                plan["shots"][1], plan["canvas"], {"first": "../leak.png", "last": "last.png"}, "prefix"
            )

    def test_revision_tracks_bytes(self):
        image = self.fake_png()
        self.spec["scenes"][0]["first"] = image
        a = compile_plan(self.spec, self.root)
        self.assertEqual(a, compile_plan(self.spec, self.root))
        with (self.root / image).open("ab") as dest:
            dest.write(b"new")
        self.assertNotEqual(a["revision"], compile_plan(self.spec, self.root)["revision"])
