"""Batch planning and calibration on synthetic timing rows. Billing is never contacted."""

import csv
import sys
from pathlib import Path
from unittest.mock import patch

from support import Workspace, EXAMPLE
from test_handoff import Rehearsal, EmulatedEngine
from jx import cloud, estimates, worker
from jx.files import Error, read, write
from jx.plan import get_plan, compile_plan


class ForecastTests(Workspace):
    def test_30_minute_batch_partition(self):
        self.spec.update(seconds=1800, scenes=[{"id": "coast", "prompt": "shoreline", "seconds": 1800}])
        plan = compile_plan(self.spec, self.root)
        baseline = estimates.forecast(plan)
        limited = estimates.forecast(plan, max_cu=8)
        self.assertEqual(baseline["batch_count"], 15)
        self.assertEqual(limited["batch_count"], 22)
        self.assertEqual(limited["estimate_cu"], 141.905)
        self.assertGreater(limited["estimate_cu"], baseline["estimate_cu"])
        self.assertEqual(sum(b["duration_seconds"] for b in limited["batches"]), 1800)
        self.assertEqual(sum(b["count"] for b in limited["batches"]), 150)
        self.assertTrue(all(b["cu"] <= 8 * 0.95 for b in limited["batches"]))
        self.assertFalse(limited["automatic_launch"])
        self.assertEqual(limited["batches"][0]["start"], "coast-001")
        self.assertEqual(limited["batches"][-1]["end"], "coast-150")
        saved = estimates.save_forecast(self.root, limited)
        self.assertEqual(read(saved["forecast_file"]), limited)
        with Path(saved["batch_csv"]).open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(len(rows), 23)
        self.assertEqual(rows[-1][2], "coast-150")

    def test_limit_setup_and_too_small_for_one_shot(self):
        plan = get_plan(EXAMPLE)
        limited = estimates.forecast(plan, limit=1, setup_minutes=15)
        self.assertEqual(limited["batch_count"], 5)
        self.assertEqual(limited["setup_hours"], 1.25)
        small = estimates.forecast(plan, max_cu=0.25)
        self.assertEqual(small["status"], "insufficient_scenario")
        self.assertFalse(small["batches"])
        self.assertGreater(small["minimum_cu"], 0.25)
        self.assertEqual(estimates.summary(small)["blocked_count"], 5)
        valid = estimates.forecast(plan, max_cu=small["minimum_cu"], minutes=small["minimum_minutes"])
        self.assertEqual(valid["status"], "scenario")

    def test_source_only_no_billed_sessions(self):
        local = get_plan(self.doc)
        local["sources"] = {"clip": {}}
        result = estimates.forecast(local)
        self.assertEqual((result["batch_count"], result["estimate_cu"]), (0, 0))
        self.assertEqual(result["status"], "local_only")

    def test_measurement_filtering_and_unsupported_hardware(self):
        plan = get_plan(EXAMPLE)
        data = {
            "kind": "h3",
            "status": "complete",
            "hardware": {"gpu": "A100 fixture"},
            "measurements": [
                {"seconds": 100, "raw_frames": 240, "profile": "base/864x480/regular/full"},
                {"seconds": 500, "raw_frames": 240, "profile": "base/864x480/regular/full"},
                {"seconds": 800, "raw_frames": 240, "profile": "base/864x480/fast/full"},
            ],
        }
        path = self.root / "timing.json"
        write(path, {"report": data})
        profiles = estimates.calibrate(path, plan)
        self.assertEqual(profiles, {"base/864x480/regular/full": {"samples": 2, "seconds_per_10s": 300}})
        value = estimates.forecast(plan, profiles=profiles)
        self.assertEqual(value["calibrated_shots"], 5)
        self.assertLess(value["estimate_cu"], estimates.forecast(plan)["estimate_cu"])
        self.assertIsNone(estimates.observed_reserve([], plan["shots"][0], plan["canvas"]))
        reserve = estimates.observed_reserve(data["measurements"], plan["shots"][0], plan["canvas"])
        self.assertGreater(reserve, 600)
        for bad in (
            {"kind": "demo"},
            {"hardware": {"gpu": "SIMULATOR"}},
            {"simulated": True},
            {"measurements": []},
            {"status": "failed"},
            {"measurements": [{"seconds": 2, "raw_frames": 240, "profile": "other"}]},
        ):
            write(path, dict(data, **bad))
            with self.assertRaises(Error):
                estimates.calibrate(path, plan)

    def test_worker_holds_next_shot_and_preserves_first(self):
        plan = get_plan(self.doc)
        client = Rehearsal(self.root / "local-vm")
        with (
            patch.object(worker.os.path, "ismount", return_value=True),
            patch.object(worker, "inspect_vm", return_value={"gpu": "SIMULATOR"}),
            patch.object(worker, "setup", return_value=(self.root, Path(sys.executable))),
            patch.object(worker, "prepare_weights", return_value=None),
            patch.object(
                worker, "observed_reserve", side_effect=lambda rows, shot, size: 2000 if rows else None
            ),
            patch.object(worker, "Engine", EmulatedEngine),
        ):
            approval = cloud.preview(plan, max_cu=4)["approval_id"]
            out = cloud.run(
                self.doc,
                plan,
                execute=True,
                accept_h3=True,
                allow_drive=True,
                max_cu=4,
                client=client,
                confirm=approval,
            )
        self.assertEqual(out["status"], "paused")
        self.assertTrue(out["released"])
        self.assertEqual(out["report"]["new"], 1)
        self.assertEqual(out["report"]["pause_reason"], "time_guard")
        self.assertEqual(out["report"]["time_guard"]["shot"], "enter-001")
        self.assertEqual(len(out["report"]["measurements"]), 1)
        self.assertEqual(out["delivery"], "batch_saved")
        self.assertFalse(client.active)

    def test_pause_during_setup_is_not_a_false_completion(self):
        plan = get_plan(self.doc)
        client = Rehearsal(self.root / "local-vm")
        with (
            patch.object(worker.os.path, "ismount", return_value=True),
            patch.object(worker, "inspect_vm", return_value={"gpu": "SIMULATOR"}),
            patch.object(worker, "setup", side_effect=Error("setup interrupted", "budget")),
        ):
            approval = cloud.preview(plan, max_cu=4)["approval_id"]
            out = cloud.run(
                self.doc,
                plan,
                execute=True,
                accept_h3=True,
                allow_drive=True,
                max_cu=4,
                client=client,
                confirm=approval,
            )
        self.assertEqual(out["status"], "paused")
        self.assertEqual(out["report"]["new"], 0)
        self.assertNotIn("local", out)
        self.assertTrue(out["released"])
        self.assertEqual(out["report"]["pause_reason"], "budget")
        self.assertIn("尚无新片段", out["message"])
