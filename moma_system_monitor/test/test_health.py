#!/usr/bin/env python3
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from moma_system_monitor.health import (  # noqa: E402
    ComponentSnapshot,
    HealthEvaluator,
    TopicSnapshot,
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


if __name__ == "__main__":
    unittest.main()
