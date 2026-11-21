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

    def test_mvs_health_monitors_camera_stream_and_image_topic(self):
        mvs = self.config["components"]["mvs"]
        self.assertEqual(mvs["nodes"], ["/camera_stream_node"])
        image_topic = next(
            topic
            for topic in mvs["topics"]
            if topic["name"] == "/camera/image_raw"
        )
        self.assertEqual(image_topic["type"], "sensor_msgs/Image")
        self.assertTrue(image_topic["image"])

    def test_localization_does_not_require_one_shot_initial_pose_node(self):
        nodes = self.config["components"]["global_localization"]["nodes"]
        self.assertNotIn("/publish_initial_pose", nodes)

    def test_localization_does_not_require_map_to_odom_topic(self):
        topics = self.config["components"]["global_localization"].get("topics", [])
        names = {topic["name"] for topic in topics}
        self.assertNotIn("/map_to_odom", names)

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
        self.assertIn("/dobot_v4_bringup/srv/EnableRobot", robot["services"])
        self.assertNotIn("/dobot_v4_bringup/srv/ServoJ", robot["services"])
        self.assertTrue(robot["robot_status"]["auto_enable"])
        self.assertEqual(robot["robot_status"]["allowed_modes"], [5, 7, 8])

    def test_detector_uses_http_health_instead_of_legacy_ros_service(self):
        detector = self.config["components"]["detector"]
        self.assertNotIn("/detect_node", detector.get("nodes", []))
        self.assertNotIn("/detectPic", detector.get("services", []))
        checks = detector["http_checks"]
        health = next(check for check in checks if check["name"] == "detect_health")
        self.assertEqual(health["url"], "http://127.0.0.1:8080/health")
        self.assertEqual(health["expected_status"], 200)
        self.assertEqual(health["json_field"], "code")
        self.assertEqual(str(health["expected_value"]), "0")

    def test_localization_requires_fresh_map_to_body_tf_and_initial_pose_once(self):
        localization_stage = next(
            stage for stage in self.config["stages"] if stage["id"] == "localization"
        )
        tf_checks = self.config["components"]["localization_tf"]["tf"]
        initial_pose = self.config["components"]["initial_pose"]

        self.assertIn("initial_pose", localization_stage["components"])
        self.assertIn({"parent": "map", "child": "body", "max_age_sec": 3.0}, tf_checks)
        self.assertEqual(initial_pose["topics"][0]["name"], "/initialpose")
        self.assertTrue(initial_pose["topics"][0]["once"])


if __name__ == "__main__":
    unittest.main()
