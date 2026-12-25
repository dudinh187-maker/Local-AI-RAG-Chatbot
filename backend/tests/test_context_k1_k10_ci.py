from __future__ import annotations

import unittest

from backend.eval_context_k1_k10 import run_k1_k10_offline
from backend.tests import patched_postgres


class TestContextK1K10CI(unittest.TestCase):
    def test_all_k1_k10_scenarios_pass_offline_ci(self) -> None:
        with patched_postgres():
            report = run_k1_k10_offline()
        failed = {k: v for k, v in report["scenarios"].items() if not v["passed"]}
        self.assertTrue(
            report["allPassed"],
            msg=f"K1-K10 CI failed scenarios: {failed}",
        )
        self.assertEqual(report["total"], 10)
        self.assertEqual(report["passed"], 10)


if __name__ == "__main__":
    unittest.main()
