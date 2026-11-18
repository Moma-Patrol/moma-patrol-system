#!/usr/bin/env python3
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.startup import (  # noqa: E402
    ComponentState,
    StageDefinition,
    StartupController,
)


class StartupControllerTest(unittest.TestCase):
    def setUp(self):
        self.stages = [
            StageDefinition("sensors", "传感器", 10.0, ["camera"]),
            StageDefinition("localization", "定位", 10.0, ["localization"]),
        ]
        self.controller = StartupController(self.stages)

    def test_stage_waits_for_critical_component(self):
        state = self.controller.begin_stage("sensors", now=1.0)
        self.assertEqual(state.status, "WAITING")

        state = self.controller.evaluate_stage(
            {"camera": ComponentState("camera", "STARTING", True, ["topic:no_data"])},
            now=2.0,
        )

        self.assertEqual(state.status, "WAITING")
        self.assertIn("camera:topic:no_data", state.failed_checks)

    def test_ready_stage_can_advance_in_order(self):
        self.controller.begin_stage("sensors", now=1.0)
        state = self.controller.evaluate_stage(
            {"camera": ComponentState("camera", "HEALTHY", True, [])},
            now=2.0,
        )
        self.assertEqual(state.status, "READY")

        self.controller.begin_stage("localization", now=3.0)
        self.assertEqual(self.controller.current_stage_id, "localization")

    def test_failed_stage_blocks_later_stage(self):
        self.controller.begin_stage("sensors", now=1.0)
        state = self.controller.evaluate_stage(
            {"camera": ComponentState("camera", "FAILED", True, ["node:missing"])},
            now=20.0,
        )
        self.assertEqual(state.status, "FAILED")
        self.assertFalse(self.controller.begin_stage("localization", now=21.0).status == "WAITING")

    def test_timeout_has_explicit_failed_checks(self):
        self.controller.begin_stage("sensors", now=1.0)
        state = self.controller.evaluate_stage(
            {"camera": ComponentState("camera", "STARTING", True, ["topic:no_data"])},
            now=12.0,
        )
        self.assertEqual(state.status, "FAILED")
        self.assertIn("timeout:sensors", state.failed_checks)


if __name__ == "__main__":
    unittest.main()
