#!/usr/bin/env python3
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.health import (  # noqa: E402
    ComponentSnapshot,
    HealthEvaluator,
    HttpSnapshot,
    RobotSnapshot,
    TopicSnapshot,
    probe_http,
    should_auto_enable_robot,
)


class HealthEvaluatorTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "critical": True,
            "nodes": ["/driver"],
            "topics": [
                {
                    "name": "/points",
                    "max_age_sec": 2.0,
                    "min_rate_hz": 1.0,
                }
            ],
            "services": ["/ready"],
            "tf": [{"parent": "map", "child": "base_link"}],
        }
        self.evaluator = HealthEvaluator({"camera": self.config})

    def test_node_without_topic_data_is_not_healthy(self):
        result = self.evaluator.evaluate(
            "camera",
            ComponentSnapshot(nodes={"/driver"}),
            now=10.0,
        )

        self.assertNotEqual(result.status, "HEALTHY")
        self.assertIn("topic:/points:no_data", result.failed_checks)

    def test_fresh_topic_and_all_interfaces_are_healthy(self):
        result = self.evaluator.evaluate(
            "camera",
            ComponentSnapshot(
                nodes={"/driver"},
                topics={"/points": TopicSnapshot(last_time=9.5, rate_hz=10.0)},
                services={"/ready"},
                tfs={("map", "base_link")},
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "HEALTHY")
        self.assertEqual(result.failed_checks, [])

    def test_stale_topic_is_reported_by_name(self):
        result = self.evaluator.evaluate(
            "camera",
            ComponentSnapshot(
                nodes={"/driver"},
                topics={"/points": TopicSnapshot(last_time=1.0, rate_hz=10.0)},
                services={"/ready"},
                tfs={("map", "base_link")},
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "STALE")
        self.assertIn("topic:/points:stale", result.failed_checks)

    def test_missing_service_and_tf_are_named_failures(self):
        result = self.evaluator.evaluate(
            "camera",
            ComponentSnapshot(
                nodes={"/driver"},
                topics={"/points": TopicSnapshot(last_time=9.5, rate_hz=10.0)},
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "FAILED")
        self.assertIn("service:/ready:missing", result.failed_checks)
        self.assertIn("tf:map->base_link:missing", result.failed_checks)

    def test_non_critical_failure_is_degraded(self):
        evaluator = HealthEvaluator({"optional": dict(self.config, critical=False)})
        result = evaluator.evaluate(
            "optional",
            ComponentSnapshot(nodes={"/driver"}),
            now=10.0,
        )

        self.assertEqual(result.status, "DEGRADED")

    def test_unavailable_ros_master_is_failed(self):
        result = HealthEvaluator({"master": {"critical": True}}).evaluate(
            "master",
            ComponentSnapshot(master_available=False),
            now=10.0,
        )

        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.failed_checks, ["ros_master:unavailable"])

    def test_http_health_with_expected_json_code_is_healthy(self):
        evaluator = HealthEvaluator(
            {
                "detector": {
                    "critical": True,
                    "http_checks": [
                        {
                            "name": "detect_health",
                            "url": "http://127.0.0.1:8080/health",
                            "expected_status": 200,
                            "json_field": "code",
                            "expected_value": "0",
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "detector",
            ComponentSnapshot(
                http={
                    "detect_health": HttpSnapshot(
                        reachable=True,
                        status_code=200,
                        payload={"code": "0"},
                    )
                }
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "HEALTHY")
        self.assertEqual(result.failed_checks, [])

    def test_http_health_reports_json_code_failure(self):
        evaluator = HealthEvaluator(
            {
                "detector": {
                    "critical": True,
                    "http_checks": [
                        {
                            "name": "detect_health",
                            "url": "http://127.0.0.1:8080/health",
                            "json_field": "code",
                            "expected_value": "0",
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "detector",
            ComponentSnapshot(
                http={
                    "detect_health": HttpSnapshot(
                        reachable=True,
                        status_code=200,
                        payload={"code": "1"},
                    )
                }
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "FAILED")
        self.assertIn("http:detect_health:code:expected=0:actual=1", result.failed_checks)

    def test_http_health_reports_unreachable_endpoint(self):
        evaluator = HealthEvaluator(
            {
                "detector": {
                    "critical": True,
                    "http_checks": [
                        {
                            "name": "detect_health",
                            "url": "http://127.0.0.1:8080/health",
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "detector",
            ComponentSnapshot(
                http={
                    "detect_health": HttpSnapshot(
                        reachable=False,
                        error="connection refused",
                    )
                }
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "FAILED")
        self.assertIn("http:detect_health:unreachable", result.failed_checks)

    def test_probe_http_decodes_health_payload(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"code":"0"}')

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        try:
            snapshot = probe_http(
                "http://127.0.0.1:{}/health".format(server.server_port),
                timeout_sec=1.0,
            )
        finally:
            server.shutdown()
            thread.join(timeout=2.0)
            server.server_close()

        self.assertTrue(snapshot.reachable)
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(snapshot.payload, {"code": "0"})

    def test_stale_tf_is_not_healthy_even_when_transform_is_cached(self):
        evaluator = HealthEvaluator(
            {
                "localization_tf": {
                    "critical": True,
                    "tf": [
                        {
                            "parent": "map",
                            "child": "body",
                            "max_age_sec": 2.0,
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "localization_tf",
            ComponentSnapshot(
                tfs={("map", "body")},
                tf_last_times={("map", "body"): 1.0},
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "STALE")
        self.assertIn("tf:map->body:stale", result.failed_checks)

    def test_one_shot_topic_remains_healthy_after_first_message(self):
        evaluator = HealthEvaluator(
            {
                "initial_pose": {
                    "critical": True,
                    "topics": [
                        {
                            "name": "/initialpose",
                            "once": True,
                            "max_age_sec": 0.1,
                            "min_rate_hz": 10.0,
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "initial_pose",
            ComponentSnapshot(
                topics={"/initialpose": TopicSnapshot(last_time=1.0, rate_hz=0.0)}
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "HEALTHY")

    def test_valid_image_topic_reports_image_metadata(self):
        evaluator = HealthEvaluator(
            {
                "mvs": {
                    "critical": True,
                    "nodes": ["/camera_stream"],
                    "topics": [
                        {
                            "name": "/left_camera/image",
                            "image": True,
                            "max_age_sec": 5.0,
                            "min_rate_hz": 0.1,
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "mvs",
            ComponentSnapshot(
                nodes={"/camera_stream"},
                topics={
                    "/left_camera/image": TopicSnapshot(
                        last_time=9.5,
                        rate_hz=10.0,
                        width=1280,
                        height=1024,
                        encoding="bgr8",
                        step=3840,
                        data_size=3932160,
                    )
                },
            ),
            now=10.0,
        )

        self.assertEqual(result.status, "HEALTHY")
        self.assertIn("1280x1024", result.detail)
        self.assertIn("encoding=bgr8", result.detail)
        self.assertIn("bytes=3932160", result.detail)

    def test_empty_image_data_is_not_healthy(self):
        evaluator = HealthEvaluator(
            {
                "mvs": {
                    "critical": True,
                    "nodes": ["/camera_stream"],
                    "topics": [
                        {
                            "name": "/left_camera/image",
                            "image": True,
                            "max_age_sec": 5.0,
                            "min_rate_hz": 0.1,
                        }
                    ],
                }
            }
        )

        result = evaluator.evaluate(
            "mvs",
            ComponentSnapshot(
                nodes={"/camera_stream"},
                topics={
                    "/left_camera/image": TopicSnapshot(
                        last_time=9.5,
                        rate_hz=10.0,
                        width=1280,
                        height=1024,
                        encoding="bgr8",
                        step=3840,
                        data_size=0,
                    )
                },
            ),
            now=10.0,
        )

        self.assertNotEqual(result.status, "HEALTHY")
        self.assertIn(
            "topic:/left_camera/image:image:empty", result.failed_checks
        )


class RobotHealthEvaluatorTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "critical": True,
            "robot": {
                "status_max_age_sec": 3.0,
                "status_min_rate_hz": 0.1,
                "mode_max_age_sec": 3.0,
                "error_max_age_sec": 3.0,
                "allowed_modes": [5, 7, 8],
            },
        }
        self.evaluator = HealthEvaluator({"robot": self.config})

    def healthy_snapshot(self):
        return ComponentSnapshot(
            nodes={"/cr10_robot"},
            robot=RobotSnapshot(
                status_last_time=9.5,
                status_rate_hz=10.0,
                is_connected=True,
                is_enabled=True,
                mode=5,
                mode_last_time=9.5,
                error_ids=(),
                error_last_time=9.5,
            ),
        )

    def test_connected_enabled_no_alarm_and_allowed_mode_is_healthy(self):
        result = self.evaluator.evaluate("robot", self.healthy_snapshot(), now=10.0)

        self.assertEqual(result.status, "HEALTHY")
        self.assertEqual(result.failed_checks, [])
        self.assertIn("connected=True", result.detail)
        self.assertIn("enabled=True", result.detail)
        self.assertIn("mode=5", result.detail)
        self.assertIn("alarms=none", result.detail)

    def test_alarm_ids_make_robot_failed(self):
        snapshot = self.healthy_snapshot()
        snapshot.robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=True,
            mode=5,
            mode_last_time=9.5,
            error_ids=(1537, 2001),
            error_last_time=9.5,
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "FAILED")
        self.assertIn("robot:alarm:1537,2001", result.failed_checks)

    def test_disabled_robot_is_not_healthy_even_with_allowed_mode(self):
        snapshot = self.healthy_snapshot()
        snapshot.robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=False,
            mode=5,
            mode_last_time=9.5,
            error_ids=(),
            error_last_time=9.5,
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "FAILED")
        self.assertIn("robot:not_enabled", result.failed_checks)

    def test_disallowed_mode_is_not_healthy(self):
        snapshot = self.healthy_snapshot()
        snapshot.robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=True,
            mode=9,
            mode_last_time=9.5,
            error_ids=(),
            error_last_time=9.5,
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "FAILED")
        self.assertIn("robot:mode:9:not_allowed", result.failed_checks)

    def test_running_mode_is_enabled_even_if_driver_status_flag_is_idle_only(self):
        snapshot = self.healthy_snapshot()
        snapshot.robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=False,
            mode=7,
            mode_last_time=9.5,
            error_ids=(),
            error_last_time=9.5,
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "HEALTHY")

    def test_stale_status_mode_and_error_queries_are_reported(self):
        snapshot = ComponentSnapshot(
            nodes={"/cr10_robot"},
            robot=RobotSnapshot(
                status_last_time=1.0,
                status_rate_hz=10.0,
                is_connected=True,
                is_enabled=True,
                mode=5,
                mode_last_time=1.0,
                error_ids=(),
                error_last_time=1.0,
            ),
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "STALE")
        self.assertIn("robot_status:stale", result.failed_checks)
        self.assertIn("robot_mode:stale", result.failed_checks)
        self.assertIn("robot_error:stale", result.failed_checks)

    def test_failed_read_only_query_is_not_healthy(self):
        snapshot = self.healthy_snapshot()
        snapshot.robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=True,
            mode=None,
            mode_error="service call failed",
            error_ids=(),
            error_last_time=9.5,
            error_error="service call failed",
        )

        result = self.evaluator.evaluate("robot", snapshot, now=10.0)

        self.assertEqual(result.status, "FAILED")
        self.assertIn("robot_mode:query_failed", result.failed_checks)
        self.assertIn("robot_error:query_failed", result.failed_checks)

    def test_auto_enable_is_allowed_for_connected_disabled_robot_without_alarm(self):
        robot = RobotSnapshot(
            status_last_time=9.5,
            status_rate_hz=10.0,
            is_connected=True,
            is_enabled=False,
            mode=4,
            mode_last_time=9.5,
            error_ids=(),
            error_last_time=9.5,
        )

        self.assertTrue(should_auto_enable_robot(robot, now=10.0))

    def test_auto_enable_is_blocked_by_alarm_or_stale_error_query(self):
        alarmed_robot = RobotSnapshot(
            is_connected=True,
            mode=4,
            error_ids=(1537,),
            error_last_time=9.5,
        )
        stale_robot = RobotSnapshot(
            is_connected=True,
            mode=4,
            error_ids=(),
            error_last_time=1.0,
        )

        self.assertFalse(should_auto_enable_robot(alarmed_robot, now=10.0))
        self.assertFalse(should_auto_enable_robot(stale_robot, now=10.0))

    def test_auto_enable_respects_retry_interval(self):
        robot = RobotSnapshot(
            is_connected=True,
            mode=4,
            error_ids=(),
            error_last_time=9.5,
        )

        self.assertFalse(
            should_auto_enable_robot(robot, now=10.0, last_attempt=9.5)
        )

    def test_auto_enable_requires_fresh_robot_status(self):
        robot = RobotSnapshot(
            status_last_time=1.0,
            is_connected=True,
            mode=4,
            mode_last_time=9.5,
            error_ids=(),
            error_last_time=9.5,
        )

        self.assertFalse(should_auto_enable_robot(robot, now=10.0))


if __name__ == "__main__":
    unittest.main()
