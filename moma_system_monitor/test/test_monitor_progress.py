#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.progress import format_health_progress  # noqa: E402


class MonitorProgressTest(unittest.TestCase):
    def test_progress_lists_active_components_and_failed_checks(self):
        health = SimpleNamespace(
            startup_state=SimpleNamespace(
                status=2,
                stage_index=2,
                stage_total=8,
                stage_name="传感器启动",
                stage_id="sensors",
                progress=0.125,
                waiting_for="realsense:topic:/camera/depth/image_raw:no_data, mvs:node:any:missing",
                error="",
            ),
            components=[
                SimpleNamespace(
                    name="realsense",
                    status=1,
                    detail="topic:/camera/depth/image_raw:no_data",
                    message_age=0.0,
                    observed_rate=0.0,
                ),
                SimpleNamespace(
                    name="mvs",
                    status=1,
                    detail="node:any:missing",
                    message_age=0.0,
                    observed_rate=0.0,
                ),
                SimpleNamespace(
                    name="detector",
                    status=6,
                    detail="service:/detectPic:missing",
                    message_age=0.0,
                    observed_rate=0.0,
                ),
            ],
        )

        output = "\n".join(format_health_progress(health))

        self.assertIn("stage 2/8", output)
        self.assertIn("WAITING", output)
        self.assertIn("realsense STARTING", output)
        self.assertIn("mvs STARTING", output)
        self.assertNotIn("detector", output)


if __name__ == "__main__":
    unittest.main()
