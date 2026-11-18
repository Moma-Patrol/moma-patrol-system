#!/usr/bin/env python3
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.console_view import ConsoleView  # noqa: E402


class ConsoleViewTest(unittest.TestCase):
    def setUp(self):
        self.view = ConsoleView()

    def test_render_shows_stage_progress_and_waiting_condition(self):
        state = SimpleNamespace(
            status="WAITING",
            stage_index=2,
            stage_total=5,
            stage_id="localization",
            stage_name="定位系统启动",
            progress=0.4,
            waiting_for="fast_lio:topic:/Odometry:no_data",
            error="",
        )
        components = [
            SimpleNamespace(name="fast_lio", status="STARTING", detail="waiting", critical=True),
        ]

        lines = self.view.render(state, components, [], terminal_size=(100, 30))
        text = "\n".join(lines)
        self.assertIn("[2/5] 定位系统启动", text)
        self.assertIn("fast_lio:topic:/Odometry:no_data", text)
        self.assertIn("STARTING", text)

    def test_render_shows_error_and_healthy_completion(self):
        state = SimpleNamespace(
            status="HEALTHY",
            stage_index=5,
            stage_total=5,
            stage_id="complete",
            stage_name="系统就绪",
            progress=1.0,
            waiting_for="",
            error="previous error",
        )
        lines = self.view.render(state, [], ["camera:failed"], terminal_size=(80, 20))
        text = "\n".join(lines)
        self.assertIn("HEALTHY", text)
        self.assertIn("previous error", text)
        self.assertIn("camera:failed", text)

    def test_render_without_monitor_data_is_waiting(self):
        lines = self.view.render(None, [], [], terminal_size=(80, 20))
        self.assertIn("WAITING FOR MONITOR", "\n".join(lines))

    def test_render_converts_ros_numeric_status_codes(self):
        state = SimpleNamespace(
            status=2,
            stage_index=2,
            stage_total=5,
            stage_id="sensors",
            stage_name="传感器启动",
            progress=0.4,
            waiting_for="realsense:topic:no_data",
            error="",
        )
        component = SimpleNamespace(
            name="realsense",
            status=1,
            detail="topic:no_data",
        )

        lines = self.view.render(state, [component], [], terminal_size=(100, 20))
        text = "\n".join(lines)

        self.assertIn("SYSTEM: WAITING", text)
        self.assertIn("realsense", text)
        self.assertIn("STARTING", text)


if __name__ == "__main__":
    unittest.main()
