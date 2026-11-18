#!/usr/bin/env python3
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.health import ComponentSnapshot  # noqa: E402
from moma_system_monitor.monitor_core import MonitorCore  # noqa: E402


class MonitorCoreTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "stages": [
                {"id": "sensors", "name": "传感器", "timeout_sec": 5.0, "components": ["camera"]},
                {"id": "complete", "name": "就绪", "timeout_sec": 1.0, "components": []},
            ],
            "components": {
                "camera": {"critical": True, "nodes": ["/camera"]},
            },
        }

    def test_begin_and_wait_report_named_failure(self):
        core = MonitorCore(self.config)
        state = core.begin_stage("sensors", now=1.0)
        self.assertEqual(state.status, "WAITING")

        state, ready, failures = core.wait_snapshot(
            {"camera": ComponentSnapshot()}, now=2.0
        )

        self.assertFalse(ready)
        self.assertEqual(state.status, "WAITING")
        self.assertIn("camera:node:/camera:missing", failures)

    def test_wait_becomes_ready_after_component_health(self):
        core = MonitorCore(self.config)
        core.begin_stage("sensors", now=1.0)
        state, ready, failures = core.wait_snapshot(
            {"camera": ComponentSnapshot(nodes={"/camera"})}, now=2.0
        )

        self.assertTrue(ready)
        self.assertEqual(state.status, "READY")
        self.assertEqual(failures, [])

    def test_unknown_stage_is_rejected(self):
        core = MonitorCore(self.config)
        state = core.begin_stage("unknown", now=1.0)
        self.assertEqual(state.status, "FAILED")
        self.assertIn("stage:unknown:unknown", state.failed_checks)


if __name__ == "__main__":
    unittest.main()
