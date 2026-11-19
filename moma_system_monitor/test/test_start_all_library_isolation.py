#!/usr/bin/env python3
import unittest
from pathlib import Path


START_ALL = Path(__file__).resolve().parents[2] / "start_all.sh"


class StartAllLibraryIsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = START_ALL.read_text()

    def test_common_ros_setup_clears_inherited_library_environment(self):
        self.assertIn(
            'ROS_SETUP="unset LD_LIBRARY_PATH LD_PRELOAD && source',
            self.script,
        )

    def test_mvs_setup_is_explicitly_scoped(self):
        self.assertIn(
            'MVS_SETUP="${ROS_SETUP} && export LD_PRELOAD= && export LD_LIBRARY_PATH=',
            self.script,
        )
        self.assertIn('MVS_SETUP}', self.script)

    def test_realsense_and_livox_use_common_ros_setup(self):
        self.assertIn(
            '"${ROS_SETUP} && roslaunch realsense2_camera rs_camera.launch"',
            self.script,
        )
        self.assertIn(
            '"${ROS_SETUP} && roslaunch livox_ros_driver2 msg_MID360.launch"',
            self.script,
        )

    def test_mvs_and_localization_use_mvs_setup(self):
        self.assertIn('"${MVS_SETUP} && rosrun mvs camera_stream"', self.script)
        self.assertNotIn("rosrun mvs_ros_pkg grabImgWithTrigger", self.script)
        self.assertIn('"${MVS_SETUP} && roslaunch lm_bringup', self.script)

    def test_mvs_startup_does_not_require_the_legacy_trigger_config(self):
        self.assertNotIn("MVS_CONFIG=", self.script)
        self.assertNotIn('"${MVS_CONFIG}"', self.script)

    def test_console_starts_only_after_monitor_service_is_ready(self):
        wait_marker = "rospy.wait_for_service('/moma_system/get_health'"
        console_marker = "console_monitor.py'"
        split_marker = 'tmux split-window -h -t "${SESSION}:monitor.0"'

        self.assertIn(wait_marker, self.script)
        self.assertNotIn('rosservice wait /moma_system/get_health', self.script)
        self.assertIn('rospy.init_node(', self.script)
        self.assertLess(self.script.index('rospy.init_node('), self.script.index(wait_marker))
        self.assertLess(self.script.index(wait_marker), self.script.index(console_marker))
        self.assertLess(self.script.index(wait_marker), self.script.index(split_marker))


if __name__ == "__main__":
    unittest.main()
