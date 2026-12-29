"""The portable board must retain CLI totals and keep untrusted user text as data."""

import json
import random
import shutil
import subprocess
import unittest

from support import Workspace, EXAMPLE, RELEASE, SKILL
from jx import estimates, planning
from jx.files import write
from jx.plan import compile_plan, get_plan


class Planning(Workspace):
    def test_plan_private_text_is_data(self):
        self.spec["title"] = "标题</script><img src=x onerror=fail()>"
        self.spec["scenes"][0]["prompt"] = "hello </script><script>bad</script> & world"
        plan = compile_plan(self.spec, self.root)
        forecast = estimates.forecast(plan)
        html = planning.board(plan, forecast).decode("utf8")
        self.assertNotIn(self.spec["title"], html)
        self.assertNotIn("<script>bad</script>", html)
        self.assertIn("connect-src 'none'", html)
        content = html.split('<script id="planData" type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(content)["title"], self.spec["title"])

    @unittest.skipUnless(
        shutil.which("node"), "Node.js is only needed for cross-language arithmetic checks"
    )
    def test_cli_and_page_budget_scenarios(self):
        plans = [get_plan(EXAMPLE), get_plan(SKILL / "assets" / "motion.json")]
        self.spec.update(
            seconds=1800,
            scenes=[{"id": "a", "seconds": 1800, "prompt": "a", "inside": "motion", "guide_frames": 39}],
        )
        plans.append(compile_plan(self.spec, self.root))
        cases = []
        gen = random.Random(761)
        for plan in plans:
            expected = [estimates.forecast(plan)]
            for j in range(80):
                profiles = (
                    {"base/864x480/regular/full": {"samples": 2, "seconds_per_10s": gen.uniform(56, 971)}}
                    if j % 4 == 0
                    else {}
                )
                expected.append(
                    estimates.forecast(
                        plan,
                        max_cu=None if j % 3 == 0 else gen.uniform(0.35, 22.5),
                        limit=None if j % 2 else gen.randint(1, 45),
                        unit_rate=gen.uniform(0.17, 21.72),
                        sec_per_10=gen.randint(35, 1220),
                        setup_minutes=gen.uniform(1, 23),
                        minutes=gen.randint(6, 310),
                        attempts=gen.uniform(1, 3),
                        profiles=profiles,
                    )
                )
            cases.append({"data": planning.planning_data(plan, expected[0]), "expected": expected})
        data = self.root / "cases.json"
        write(data, cases)
        result = subprocess.run(
            ["node", RELEASE / "tests" / "plan_contract.js", data], timeout=40, capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
