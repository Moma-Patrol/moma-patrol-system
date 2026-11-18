#!/usr/bin/env python3
import unittest
from pathlib import Path

import yaml


CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "health.yaml"


class HealthConfigTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = yaml.safe_load(CONFIG_PATH.read_text())

    def test_realsense_health_uses_published_rectified_depth_topic(self):
        topics = self.config["components"]["realsense"]["topics"]
        names = {topic["name"] for topic in topics}
        self.assertIn("/camera/depth/image_rect_raw", names)
        self.assertNotIn("/camera/depth/image_raw", names)

    def test_livox_health_uses_custom_message_type(self):
        topics = self.config["components"]["livox"]["topics"]
        livox_topic = next(topic for topic in topics if topic["name"] == "/livox/lidar")
        self.assertEqual(livox_topic["type"], "livox_ros_driver2/CustomMsg")

    def test_localization_does_not_require_one_shot_initial_pose_node(self):
        nodes = self.config["components"]["global_localization"]["nodes"]
        self.assertNotIn("/publish_initial_pose", nodes)

    def test_robot_health_accepts_cr10_driver_node(self):
        nodes = self.config["components"]["robot"]["nodes"]
        self.assertIn("/cr10_robot", nodes)

    def test_robot_health_requires_passive_status_and_read_only_controller_checks(self):
        robot = self.config["components"]["robot"]
        status_topic = next(
            topic
            for topic in robot["robot_status"]["topics"]
            if topic["name"] == "/dobot_v4_bringup/msg/RobotStatus"
        )

        self.assertEqual(status_topic["type"], "dobot_v4_bringup/RobotStatus")
        self.assertIn("/dobot_v4_bringup/srv/RobotMode", robot["services"])
        self.assertIn("/dobot_v4_bringup/srv/GetErrorID", robot["services"])
        self.assertNotIn("/dobot_v4_bringup/srv/EnableRobot", robot["services"])
        self.assertNotIn("/dobot_v4_bringup/srv/ServoJ", robot["services"])
        self.assertEqual(robot["robot_status"]["allowed_modes"], [5, 7, 8])


if __name__ == "__main__":
    unittest.main()
