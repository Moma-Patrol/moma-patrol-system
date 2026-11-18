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


if __name__ == "__main__":
    unittest.main()
