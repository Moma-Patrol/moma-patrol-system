#!/usr/bin/env python3
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from moma_system_monitor.runtime_audio import RuntimeAudio, network_connected, upload_network_ready


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.events = []
        self.logic = RuntimeAudio(self.events.append, clock=lambda: self.now)

    def kinds(self):
        return [e["event"] for e in self.events]

    def net(self, state):
        self.logic.network(state)
        return self.logic.network(state)

    def test_joy_initial_timeout_once_then_connection(self):
        self.logic.tick()
        self.assertEqual(self.kinds(), [])
        self.now += 6
        self.logic.tick()
        self.logic.tick()
        self.logic.joy([0], [0])
        self.assertEqual(self.kinds(), ["joy_failed", "joy_connected"])

    def test_joy_heartbeat_stays_connected_then_reconnects(self):
        for _ in range(10):
            self.logic.joy([0], [0])
            self.now += 0.1
            self.logic.tick()
        self.now += 3
        self.logic.tick()
        self.logic.joy([0], [0])
        self.assertEqual(self.kinds(), ["joy_connected", "joy_failed", "joy_connected"])

    def test_empty_joy_does_not_confirm_connection(self):
        self.logic.joy([], [])
        self.assertEqual(self.kinds(), [])

    def test_network_debounce_unknown_does_not_fabricate_disconnect(self):
        self.logic.network(True)
        self.logic.network(None)
        self.logic.network(True)
        self.assertEqual(self.kinds(), [])
        self.logic.network(True)
        self.logic.network(None)
        self.assertEqual(self.kinds(), ["network_connected"])

    def test_network_without_backlog(self):
        self.net(True)
        self.net(False)
        self.net(True)
        self.assertEqual(self.kinds(), ["network_connected", "network_disconnected", "network_connected"])

    def test_cached_message_requires_persistent_unfinished_jobs(self):
        self.net(True)
        self.logic.upload_state({"pending": 2, "unfinished": 2})
        self.net(False)
        self.logic.upload_state({"pending": 2, "unfinished": 2})
        self.net(True)
        self.assertEqual(self.kinds(), ["network_connected", "network_cached"])

    def test_new_picture_while_offline_announces_cache_once(self):
        self.net(False)
        self.logic.upload_state({"pending": 1, "unfinished": 1})
        self.logic.upload_state({"pending": 2, "unfinished": 2})
        self.assertEqual(self.kinds(), ["network_disconnected", "network_cached"])

    def test_robot_idle_noise_and_unrequested_motion_do_not_announce(self):
        self.logic.arm_connection(True)
        self.logic.arm_feedback({"controller_timer": 1, "RunningStatus": 1})
        self.logic.arm_feedback({"controller_timer": 2, "RunningStatus": 1})
        self.assertEqual(self.kinds(), [])
        self.logic.patrol_event({"event": "arm_work_requested", "operation_id": "A"})
        self.logic.arm_feedback({"controller_timer": 3, "RunningStatus": 0, "robot_mode": 5, "qd_actual": [0.05]})
        self.assertEqual(self.kinds(), [])

    def test_motion_feedback_announces_once_per_requested_action(self):
        self.logic.arm_connection(True)
        self.logic.arm_feedback({"controller_timer": 1})
        self.logic.patrol_event({"event": "arm_work_requested", "operation_id": "A"})
        for timer in (2, 3, 4):
            self.logic.arm_feedback({"controller_timer": timer, "RunningStatus": 1})
        self.logic.patrol_event({"event": "arm_work_finished", "operation_id": "A"})
        self.logic.arm_feedback({"controller_timer": 5, "RunningStatus": 1})
        self.assertEqual(self.kinds(), ["arm_working"])
        self.assertEqual(self.events[0]["event_id"], "arm-working:A")

    def test_jog_and_mode_feedback_paths(self):
        for flag in ({"JogStatus": 1}, {"robot_mode": 7}, {"robot_mode": 8}):
            self.logic.arm_connection(True)
            self.logic.patrol_event({"event": "arm_work_requested", "operation_id": str(flag)})
            self.logic.arm_feedback(dict(flag, controller_timer=self.now))
            self.now += 1
            self.logic.arm_feedback(dict(flag, controller_timer=self.now))
            self.now += 1
        self.assertEqual(self.kinds(), ["arm_working"] * 3)

    def test_disconnected_or_frozen_controller_does_not_confirm_motion(self):
        self.logic.patrol_event({"event": "arm_work_requested", "operation_id": "A"})
        self.logic.arm_feedback({"controller_timer": 1, "RunningStatus": 1})
        self.logic.arm_feedback({"controller_timer": 2, "RunningStatus": 1})
        self.logic.arm_connection(True)
        self.logic.arm_feedback({"controller_timer": 2, "RunningStatus": 1})
        self.assertEqual(self.kinds(), [])
        self.now += 4
        self.logic.arm_feedback({"controller_timer": 3, "RunningStatus": 1})
        self.assertEqual(self.kinds(), [])

    def test_nmcli_link_and_valid_address_are_required(self):
        def probe(text, returncode=0):
            def runner(command, **kwargs):
                if "IN-USE,SSID" in command:
                    return SimpleNamespace(stdout="*:JXXT\n", returncode=0)
                return SimpleNamespace(stdout=text, returncode=returncode)
            return network_connected("test0", runner=runner)
        self.assertTrue(probe("100 (connected)\n192.168.1.2/24\n"))
        self.assertFalse(probe("30 (disconnected)\n"))
        self.assertFalse(probe("100 (connected)\n"))
        self.assertIsNone(probe("", 10))
        self.assertFalse(probe("100 (connected)\n169.254.1.1/16\n"))

    def ssid_probe(self, wifi, returncode=0, required="JXXT"):
        def runner(command, **kwargs):
            if "IN-USE,SSID" in command:
                return SimpleNamespace(stdout=wifi, returncode=returncode)
            return SimpleNamespace(stdout="100 (connected)\n192.168.1.2/24\n", returncode=0)
        return network_connected("test0", required_ssid=required, runner=runner)

    def test_nmcli_requires_exact_active_ssid(self):
        self.assertTrue(self.ssid_probe("*:JXXT\n"))
        for ssid in ("robotH3C_5G", "jxxt", "JXXT-guest", "my-JXXT", "JXXT ", ""):
            with self.subTest(ssid=ssid):
                self.assertFalse(self.ssid_probe("*:" + ssid + "\n"))

    def test_visible_target_is_not_the_connected_target(self):
        self.assertFalse(self.ssid_probe("*:another-network\n:JXXT\n"))
        self.assertFalse(self.ssid_probe(":JXXT\n"))
        self.assertTrue(self.ssid_probe(":another-network\n*:JXXT\n"))

    def test_nmcli_ssid_query_failure_is_unknown(self):
        self.assertIsNone(self.ssid_probe("", returncode=10))

    def test_empty_ssid_setting_never_accepts_any_network(self):
        self.assertFalse(self.ssid_probe("*:JXXT\n", required=""))

    def test_upload_gate_rejects_missing_stale_and_wrong_network(self):
        clock = lambda: 100
        for connected, checked in ((None, None), (False, 99), (True, None), (True, 90), (True, 101)):
            with self.subTest(connected=connected, checked=checked):
                self.assertFalse(upload_network_ready(connected, checked, "test0", clock=clock,
                                                      probe=lambda *a, **k: True))
        self.assertFalse(upload_network_ready(True, 99, "test0", clock=clock, probe=lambda *a, **k: False))
        self.assertFalse(upload_network_ready(True, 99, "test0", clock=clock, probe=lambda *a, **k: None))

    def test_upload_gate_rechecks_target_even_when_cached_state_is_true(self):
        called = []
        def probe(interface, required_ssid):
            called.append((interface, required_ssid))
            return True
        self.assertTrue(upload_network_ready(True, 99, "test0", "JXXT", clock=lambda: 100, probe=probe))
        self.assertEqual(called, [("test0", "JXXT")])
        def failed(*args, **kwargs):
            raise OSError("nmcli unavailable")
        self.assertFalse(upload_network_ready(True, 99, "test0", clock=lambda: 100, probe=failed))


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.logic = RuntimeAudio(self.events.append)

    def test_historical_terminal_statuses_are_ignored_on_startup(self):
        self.logic.navigation_status([('old', 1, 4), ('old2', 2, 3)])
        self.assertEqual(self.events, [])

    def test_aborted_is_announced_once_per_goal_and_new_goal_can_announce(self):
        self.logic.navigation_goal('A', 10)
        for _ in range(5):
            self.logic.navigation_status([('A', 10, 4)])
        self.logic.navigation_goal('B', 20)
        self.logic.navigation_status([('A', 10, 4), ('B', 20, 4)])
        self.assertEqual([event['goal_id'] for event in self.events], ['A', 'B'])
        self.assertEqual(self.events[0]['event_id'], 'navigation-aborted:A')

    def test_goal_observed_active_after_restart_can_announce(self):
        self.logic.navigation_status([('history', 1, 4), ('current', 20, 1)])
        self.logic.navigation_status([('history', 1, 4), ('current', 20, 4)])
        self.assertEqual([event['goal_id'] for event in self.events], ['current'])

    def test_success_preempt_reject_and_lost_do_not_use_status4_voice(self):
        self.logic.navigation_goal('A', 10)
        for status in (0, 1, 2, 3, 5, 6, 7, 8, 9):
            self.logic.navigation_status([('A', 10, status)])
        self.assertEqual(self.events, [])

    def test_old_aborted_entry_does_not_announce_for_current_goal(self):
        self.logic.navigation_goal('B', 20)
        self.logic.navigation_status([('A', 10, 4), ('B', 20, 1)])
        self.assertEqual(self.events, [])

    def test_out_of_order_goal_cannot_replace_newer_goal(self):
        self.logic.navigation_goal('B', 20)
        self.logic.navigation_goal('A', 10)
        self.logic.navigation_status([('A', 10, 4), ('B', 20, 4)])
        self.assertEqual([event['goal_id'] for event in self.events], ['B'])

    def test_newer_active_goal_replaces_previous_goal(self):
        self.logic.navigation_goal('A', 10)
        self.logic.navigation_status([('A', 10, 4), ('B', 20, 1)])
        self.logic.navigation_status([('B', 20, 4)])
        self.assertEqual([event['goal_id'] for event in self.events], ['B'])


if __name__ == "__main__":
    unittest.main()
