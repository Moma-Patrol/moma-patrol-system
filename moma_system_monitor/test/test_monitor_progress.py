#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.progress import (  # noqa: E402
    format_health_progress,
    format_startup_screen,
    screen_refresh,
    terminal_colors_enabled,
)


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

    def test_startup_screen_has_title_progress_bar_and_only_last_ten_logs(self):
        health = SimpleNamespace(
            startup_state=SimpleNamespace(
                status=2,
                stage_index=3,
                stage_total=8,
                stage_name="定位系统启动",
                stage_id="localization",
                progress=0.25,
                waiting_for="localization_tf:tf:map->body:stale",
                error="",
            )
        )
        logs = ["log-{}".format(index) for index in range(12)]

        output = format_startup_screen(health, logs, max_logs=10)

        self.assertEqual(output[0], "moma-patrol-system")
        self.assertIn("STAGE: 3/8 定位系统启动", "\n".join(output))
        self.assertIn("PROGRESS:", "\n".join(output))
        self.assertIn("█", "\n".join(output))
        self.assertNotIn("log-0", output)
        self.assertNotIn("\nlog-1\n", "\n".join(output))
        self.assertIn("log-2", "\n".join(output))
        self.assertIn("log-11", "\n".join(output))

    def test_startup_screen_supports_colored_tqdm_style_bar(self):
        health = SimpleNamespace(
            startup_state=SimpleNamespace(
                status=2,
                stage_index=3,
                stage_total=8,
                stage_name="定位系统启动",
                stage_id="localization",
                progress=0.5,
                waiting_for="localization_tf:tf:map->body:stale",
                error="",
            )
        )

        output = "\n".join(format_startup_screen(health, use_color=True))

        self.assertIn("\033[", output)
        self.assertIn("█", output)
        self.assertIn("░", output)
        self.assertIn("50.0%", output)

    def test_startup_screen_can_disable_colors_for_plain_terminals(self):
        health = SimpleNamespace(
            startup_state=SimpleNamespace(
                status=4,
                stage_index=8,
                stage_total=8,
                stage_name="系统就绪",
                stage_id="complete",
                progress=1.0,
                waiting_for="",
                error="",
            )
        )

        output = "\n".join(format_startup_screen(health, use_color=False))

        self.assertNotIn("\033[", output)
        self.assertIn("█", output)

    def test_terminal_colors_require_tty_and_respect_no_color(self):
        tty_stream = SimpleNamespace(isatty=lambda: True)
        plain_stream = SimpleNamespace(isatty=lambda: False)

        self.assertTrue(terminal_colors_enabled(tty_stream, {}))
        self.assertFalse(terminal_colors_enabled(plain_stream, {}))
        self.assertFalse(terminal_colors_enabled(tty_stream, {"NO_COLOR": "1"}))

    def test_plain_terminal_does_not_receive_screen_control_sequences(self):
        self.assertEqual(screen_refresh(False), "")
        self.assertIn("\033[2J\033[H", screen_refresh(True))

    def test_startup_screen_keeps_log_entries_single_line_and_bounded(self):
        health = SimpleNamespace(
            startup_state=SimpleNamespace(
                status=2,
                stage_index=3,
                stage_total=8,
                stage_name="定位系统启动",
                stage_id="localization",
                progress=0.5,
                waiting_for="wait:" + "x" * 200,
                error="",
            )
        )
        logs = ["first\nsecond", "x" * 200]

        output = format_startup_screen(health, logs, use_color=False)

        self.assertTrue(all("\n" not in line and "\r" not in line for line in output))
        self.assertTrue(all(len(line) <= 80 for line in output))
        self.assertIn("first second", output)


if __name__ == "__main__":
    unittest.main()
