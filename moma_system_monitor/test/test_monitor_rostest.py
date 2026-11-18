#!/usr/bin/env python3
import unittest

import rospy

from moma_system_monitor.srv import BeginStage, GetHealth, WaitUntilReady


class MonitorServicesTest(unittest.TestCase):
    def test_stage_becomes_ready_and_reports_component(self):
        rospy.wait_for_service("/moma_system/begin_stage", timeout=10.0)
        rospy.wait_for_service("/moma_system/wait_until_ready", timeout=10.0)
        begin = rospy.ServiceProxy("/moma_system/begin_stage", BeginStage)
        wait = rospy.ServiceProxy("/moma_system/wait_until_ready", WaitUntilReady)
        get_health = rospy.ServiceProxy("/moma_system/get_health", GetHealth)

        self.assertTrue(begin("fake",).accepted)
        result = wait("fake", 5.0)
        self.assertTrue(result.ready, result.message)

        health = get_health()
        self.assertEqual(health.startup_state.stage_id, "fake")
        self.assertEqual(health.startup_state.status, health.startup_state.READY)
        self.assertEqual(len(health.components), 1)
        self.assertEqual(health.components[0].name, "fake_component")
        self.assertEqual(health.components[0].status, health.components[0].HEALTHY)


if __name__ == "__main__":
    import rostest

    rostest.rosrun("moma_system_monitor", "monitor_services", MonitorServicesTest)
