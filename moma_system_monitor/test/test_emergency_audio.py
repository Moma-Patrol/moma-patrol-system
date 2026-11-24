#!/usr/bin/env python3
"""Exercise emergency announcements with fake ROS inputs; never call hardware."""
import ast
from collections import deque
import importlib.util
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "src"))
from moma_system_monitor.audio_logic import parse_robot_alarm_ids, parse_travel_error_codes


def load_announcer():
    modules = {}
    for name, attributes in {
        "rospy": {},
        "moma_system_monitor.msg": {
            "ComponentHealth": object,
            "StartupState": SimpleNamespace(WAITING=2, READY=3, HEALTHY=4, FAILED=6),
        },
        "nav_msgs.msg": {"Odometry": object},
        "robot_audio_player.srv": {"GetAudioStatus": object, "PlayOnce": object},
        "std_msgs.msg": {"Int32": object, "String": object},
    }.items():
        module = ModuleType(name)
        vars(module).update(attributes)
        modules[name] = module
    spec = importlib.util.spec_from_file_location("emergency_audio_under_test", PACKAGE / "scripts/audio_announce.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module.AudioAnnouncer


class EmergencyParsingTests(unittest.TestCase):
    def test_travel_known_payload_and_either_controller(self):
        self.assertEqual(parse_travel_error_codes("Error_code1: 0x5442, Error_code2: 0x5442"), (0x5442, 0x5442))
        self.assertEqual(parse_travel_error_codes("Error_code2: 0X5442, Error_code1: 0x0"), (0, 0x5442))

    def test_travel_malformed_or_partial_is_unknown(self):
        for text in ("", "Error_code1: 0x0", "Error_code1: x, Error_code2: 0x0",
                     "Error_code1: 0x0, Error_code1: 0x0", "unavailable"):
            with self.subTest(text=text):
                self.assertIsNone(parse_travel_error_codes(text))

    def test_robot_alarm_ids_and_exact_matching(self):
        self.assertEqual(parse_robot_alarm_ids({"robot:alarm:1537,42"}), {1537, 42})
        self.assertEqual(parse_robot_alarm_ids({"robot:alarm:11537"}), {11537})
        self.assertEqual(parse_robot_alarm_ids(set()), set())

    def test_failed_stale_or_malformed_robot_result_is_unknown(self):
        for checks in ({"robot_error:query_failed"}, {"robot:alarm:1537", "robot_error:stale"},
                       {"robot_error:no_data"}, {"robot:alarm:"}, {"robot:alarm:invalid"}):
            with self.subTest(checks=checks):
                self.assertIsNone(parse_robot_alarm_ids(checks))


class EmergencyAnnouncementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.announcer_class = load_announcer()

    def setUp(self):
        self.node = self.announcer_class.__new__(self.announcer_class)
        self.node._condition = threading.Condition()
        self.node._queue = deque()
        self.node._queued_keys = set()
        self.node._emergency_active = set()
        self.node._emergency_sequence = 0
        self.node._active_faults = set()
        self.node._stage = None
        self.node.event_files = {name: name + ".mp3" for name in (
            "base_emergency_stop", "arm_emergency_stop", "robot_alarm")}

    def base(self, text):
        self.node._travel_error_callback(SimpleNamespace(data=text))

    def arm(self, *checks):
        self.node._component_callback(SimpleNamespace(name="robot", failed_checks=list(checks)))

    def files(self):
        return [item[0] for item in self.node._queue]

    def ready(self):
        self.node._stage = SimpleNamespace(stage_id="complete", status=3)

    def test_base_held_then_released_and_pressed_again(self):
        pressed = "Error_code1: 0x5442, Error_code2: 0x5442"
        for _ in range(3):
            self.base(pressed)
        self.assertEqual(self.files(), ["base_emergency_stop.mp3"])
        self.base("Error_code1: 0x0, Error_code2: 0x0")
        self.base(pressed)
        self.assertEqual(self.files(), ["base_emergency_stop.mp3"] * 2)

    def test_base_invalid_message_does_not_rearm(self):
        self.base("Error_code1: 0x5442, Error_code2: 0x0")
        self.base("Error_code1: 0x0")
        self.base("unavailable")
        self.base("Error_code1: 0x5442, Error_code2: 0x0")
        self.assertEqual(len(self.files()), 1)

    def test_base_other_code_is_not_emergency(self):
        self.base("Error_code1: 0x54420, Error_code2: 0x0")
        self.assertEqual(self.files(), [])
        self.base("Error_code1: 0x0, Error_code2: 0x5442")
        self.assertEqual(self.files(), ["base_emergency_stop.mp3"])

    def test_arm_emergency_before_startup_is_ready(self):
        self.arm("robot:alarm:1537")
        self.arm("robot:alarm:1537")
        self.assertEqual(self.files(), ["arm_emergency_stop.mp3"])

    def test_arm_valid_clear_then_repress(self):
        self.arm("robot:alarm:1537")
        self.arm()
        self.arm("robot:alarm:1537")
        self.assertEqual(self.files(), ["arm_emergency_stop.mp3"] * 2)

    def test_arm_failed_and_stale_query_do_not_rearm(self):
        self.arm("robot:alarm:1537")
        self.arm("robot_error:query_failed")
        self.arm("robot_error:stale", "robot:alarm:1537")
        self.arm("robot:alarm:1537")
        self.assertEqual(len(self.files()), 1)

    def test_arm_emergency_does_not_duplicate_generic_alarm(self):
        self.ready()
        self.arm("robot:alarm:1537")
        self.assertEqual(self.files(), ["arm_emergency_stop.mp3"])

    def test_other_arm_alarm_remains_reported(self):
        self.ready()
        self.arm("robot:alarm:11537")
        self.assertEqual(self.files(), ["robot_alarm.mp3"])

    def test_mixed_arm_alarms_report_both_meanings_once(self):
        self.ready()
        self.arm("robot:alarm:1537,42")
        self.arm("robot:alarm:1537,42")
        self.assertEqual(self.files(), ["arm_emergency_stop.mp3", "robot_alarm.mp3"])

    def test_base_and_arm_are_independent(self):
        self.base("Error_code1: 0x5442, Error_code2: 0x5442")
        self.arm("robot:alarm:1537")
        self.assertEqual(self.files(), ["base_emergency_stop.mp3", "arm_emergency_stop.mp3"])

    def test_startup_reset_does_not_repeat_a_held_emergency(self):
        self.base("Error_code1: 0x5442, Error_code2: 0x5442")
        self.node.stage_files = {}
        self.node.ready_file = self.node.failed_file = ""
        self.node._startup_announced = set()
        self.node._startup_callback(SimpleNamespace(stage_id="environment", stage_started_at=1, status=2))
        self.base("Error_code1: 0x5442, Error_code2: 0x5442")
        self.assertEqual(self.files(), ["base_emergency_stop.mp3"])


class RobotQueryResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load only the adapter method to avoid requiring a running ROS master,
        # generated messages, or a real controller when testing service failures.
        tree = ast.parse((PACKAGE / "scripts/system_monitor_node.py").read_text())
        method = next(node for node in ast.walk(tree)
                      if isinstance(node, ast.FunctionDef) and node.name == "_probe_robot_controller_once")
        namespace = {"time": time, "rospy": SimpleNamespace(wait_for_service=Mock())}
        exec(compile(ast.Module(body=[method], type_ignores=[]), "robot-query-under-test", "exec"), namespace)
        cls.probe = staticmethod(namespace["_probe_robot_controller_once"])

    def node(self, res, error_ids):
        node = Mock()
        node.robot_mode_proxy.return_value = SimpleNamespace(res=5)
        node.robot_error_proxy.return_value = SimpleNamespace(res=res, error_id=error_ids)
        return node

    def test_zero_result_accepts_emergency_code(self):
        node = self.node(0, [1537])
        self.probe(node)
        self.assertEqual(node.robot_runtime.record_errors.call_args[0][0], [1537])
        node.robot_runtime.record_error_query_error.assert_not_called()

    def test_nonzero_result_does_not_clear_emergency(self):
        node = self.node(-1, [])
        self.probe(node)
        node.robot_runtime.record_errors.assert_not_called()
        node.robot_runtime.record_error_query_error.assert_called_once()

    def test_valid_empty_result_can_clear_emergency(self):
        node = self.node(0, [])
        self.probe(node)
        self.assertEqual(node.robot_runtime.record_errors.call_args[0][0], [])
        node.robot_runtime.record_error_query_error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
