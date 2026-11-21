"""ROS-independent component health evaluation."""

import json
from urllib import error as urllib_error
from urllib import request as urllib_request
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional, Set, Tuple


@dataclass(frozen=True)
class TopicSnapshot:
    last_time: float = 0.0
    rate_hz: float = 0.0
    frame_id: str = ""
    width: int = 0
    height: int = 0
    encoding: str = ""
    step: int = 0
    data_size: int = 0
    action_failure: str = ""
    action_failure_age: float = 0.0


@dataclass(frozen=True)
class RobotSnapshot:
    status_last_time: float = 0.0
    status_rate_hz: float = 0.0
    is_connected: bool = False
    is_enabled: bool = False
    mode: Optional[int] = None
    mode_last_time: float = 0.0
    mode_error: str = ""
    error_ids: Tuple[int, ...] = ()
    error_last_time: float = 0.0
    error_error: str = ""


@dataclass(frozen=True)
class HttpSnapshot:
    reachable: bool = False
    status_code: int = 0
    payload: object = None
    error: str = ""


@dataclass
class ComponentSnapshot:
    master_available: bool = True
    nodes: Set[str] = field(default_factory=set)
    topics: Dict[str, TopicSnapshot] = field(default_factory=dict)
    services: Set[str] = field(default_factory=set)
    actions: Set[str] = field(default_factory=set)
    tfs: Set[Tuple[str, str]] = field(default_factory=set)
    tf_last_times: Dict[Tuple[str, str], float] = field(default_factory=dict)
    http: Dict[str, HttpSnapshot] = field(default_factory=dict)
    robot: Optional[RobotSnapshot] = None


@dataclass
class HealthResult:
    name: str
    status: str
    critical: bool
    detail: str = ""
    failed_checks: list = field(default_factory=list)
    last_update: float = 0.0
    message_age: float = 0.0
    observed_rate: float = 0.0
    metadata: list = field(default_factory=list)


def probe_http(url, timeout_sec=2.0):
    """Fetch a JSON health endpoint without raising transport exceptions."""

    request = urllib_request.Request(
        url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib_request.urlopen(request, timeout=float(timeout_sec)) as response:
            raw_payload = response.read().decode("utf-8")
            try:
                payload = json.loads(raw_payload)
            except (TypeError, ValueError):
                payload = None
            return HttpSnapshot(
                reachable=True,
                status_code=int(response.status),
                payload=payload,
            )
    except urllib_error.HTTPError as exc:
        payload = None
        try:
            raw_payload = exc.read().decode("utf-8")
            payload = json.loads(raw_payload)
        except (TypeError, ValueError, OSError):
            pass
        return HttpSnapshot(
            reachable=True,
            status_code=int(exc.code),
            payload=payload,
            error=str(exc),
        )
    except (urllib_error.URLError, OSError, ValueError) as exc:
        return HttpSnapshot(reachable=False, error=str(exc))


def should_auto_enable_robot(
    robot,
    now,
    status_max_age_sec=3.0,
    mode_max_age_sec=3.0,
    error_max_age_sec=3.0,
    last_attempt=0.0,
    retry_interval_sec=2.0,
):
    """Guard automatic EnableRobot with fresh, safe read-only state."""

    if robot is None or not robot.is_connected or robot.mode != 4:
        return False
    if robot.status_last_time <= 0.0:
        return False
    if (
        status_max_age_sec > 0.0
        and float(now) - float(robot.status_last_time) > float(status_max_age_sec)
    ):
        return False
    if robot.mode_error or robot.mode_last_time <= 0.0:
        return False
    if (
        mode_max_age_sec > 0.0
        and float(now) - float(robot.mode_last_time) > float(mode_max_age_sec)
    ):
        return False
    if robot.error_error or robot.error_last_time <= 0.0 or robot.error_ids:
        return False
    if (
        error_max_age_sec > 0.0
        and float(now) - float(robot.error_last_time) > float(error_max_age_sec)
    ):
        return False
    if (
        last_attempt > 0.0
        and float(now) - float(last_attempt) < float(retry_interval_sec)
    ):
        return False
    return True


class HealthEvaluator:
    """Evaluate configured component requirements against a graph snapshot."""

    def __init__(self, config):
        self.config = config or {}

    def evaluate(self, name, snapshot, now):
        definition = self.config.get(name, {})
        critical = bool(definition.get("critical", True))
        failures = []
        observations = []
        image_details = []

        if not snapshot.master_available:
            failures.append("ros_master:unavailable")

        required_nodes = set(definition.get("nodes", []))
        if required_nodes:
            if definition.get("any_node", False):
                if not required_nodes.intersection(snapshot.nodes):
                    failures.append("node:any:missing")
            else:
                for node in sorted(required_nodes - snapshot.nodes):
                    failures.append("node:{}:missing".format(node))

        for topic in definition.get("topics", []):
            topic_name = topic["name"]
            observation = snapshot.topics.get(topic_name)
            if observation is None or observation.last_time <= 0.0:
                failures.append("topic:{}:no_data".format(topic_name))
                continue

            age = max(0.0, float(now) - float(observation.last_time))
            observations.append((age, float(observation.rate_hz)))
            if topic.get("once", False):
                continue
            max_age = float(topic.get("max_age_sec", 0.0))
            min_rate = float(topic.get("min_rate_hz", 0.0))
            if max_age > 0.0 and age > max_age:
                failures.append("topic:{}:stale".format(topic_name))
            if min_rate > 0.0 and observation.rate_hz < min_rate:
                failures.append("topic:{}:rate".format(topic_name))
            expected_frame_id = str(topic.get("frame_id_contains", ""))
            if expected_frame_id and expected_frame_id not in observation.frame_id:
                failures.append(
                    "topic:{}:frame_id:{}".format(
                        topic_name, observation.frame_id or "missing"
                    )
                )
            if topic.get("image", False):
                image_details.append(
                    "image:{}={}x{} encoding={} step={} bytes={}".format(
                        topic_name,
                        observation.width,
                        observation.height,
                        observation.encoding or "missing",
                        observation.step,
                        observation.data_size,
                    )
                )
                if observation.width <= 0 or observation.height <= 0:
                    failures.append(
                        "topic:{}:image:invalid_dimensions".format(topic_name)
                    )
                if not observation.encoding:
                    failures.append(
                        "topic:{}:image:encoding_missing".format(topic_name)
                    )
                if observation.step <= 0:
                    failures.append(
                        "topic:{}:image:step_invalid".format(topic_name)
                    )
                if observation.data_size <= 0:
                    failures.append("topic:{}:image:empty".format(topic_name))
                elif (
                    observation.step > 0
                    and observation.height > 0
                    and observation.data_size < observation.step * observation.height
                ):
                    failures.append("topic:{}:image:truncated".format(topic_name))
            if observation.action_failure:
                max_failure_age = float(
                    topic.get("action_failure_max_age_sec", 0.0)
                )
                if max_failure_age <= 0.0 or observation.action_failure_age <= max_failure_age:
                    failures.append(
                        "action:{}:{}".format(
                            topic_name, observation.action_failure
                        )
                    )

        for service in definition.get("services", []):
            if service not in snapshot.services:
                failures.append("service:{}:missing".format(service))

        for action in definition.get("actions", []):
            if action not in snapshot.actions:
                failures.append("action:{}:missing".format(action))

        for check in definition.get("http_checks", []):
            check_name = str(check.get("name") or check.get("url") or "unnamed")
            observation = snapshot.http.get(check_name)
            if observation is None or not observation.reachable:
                failures.append("http:{}:unreachable".format(check_name))
                continue

            expected_status = check.get("expected_status")
            if expected_status is not None and observation.status_code != int(expected_status):
                failures.append(
                    "http:{}:status:expected={}:actual={}".format(
                        check_name,
                        expected_status,
                        observation.status_code,
                    )
                )

            json_field = check.get("json_field")
            if json_field:
                payload = observation.payload
                actual = payload.get(json_field) if isinstance(payload, dict) else None
                expected_value = check.get("expected_value")
                if str(actual) != str(expected_value):
                    failures.append(
                        "http:{}:{}:expected={}:actual={}".format(
                            check_name,
                            json_field,
                            expected_value,
                            actual,
                        )
                    )

        for tf in definition.get("tf", []):
            pair = (tf["parent"], tf["child"])
            if pair not in snapshot.tfs:
                failures.append("tf:{}->{}:missing".format(*pair))
                continue
            max_age = float(tf.get("max_age_sec", 0.0))
            if max_age > 0.0:
                last_time = float(snapshot.tf_last_times.get(pair, 0.0))
                if last_time <= 0.0:
                    failures.append("tf:{}->{}:no_data".format(*pair))
                elif float(now) - last_time > max_age:
                    failures.append("tf:{}->{}:stale".format(*pair))

        robot_definition = definition.get("robot") or definition.get("robot_status")
        if robot_definition is not None:
            failures.extend(self._evaluate_robot(robot_definition, snapshot.robot, now))

        if not failures:
            status = "HEALTHY"
        elif any(check.endswith(":stale") for check in failures):
            status = "STALE"
        elif not critical:
            status = "DEGRADED"
        elif not snapshot.nodes and required_nodes:
            status = "STARTING"
        elif any(":no_data" in check for check in failures):
            status = "STARTING"
        else:
            status = "FAILED"

        age = max((item[0] for item in observations), default=0.0)
        rate = min((item[1] for item in observations), default=0.0)
        last_update = max(
            (float(observation.last_time) for observation in snapshot.topics.values()),
            default=0.0,
        )
        detail = "healthy" if not failures else "; ".join(failures)
        if image_details:
            detail = "{}; {}".format(detail, "; ".join(image_details))
        if robot_definition is not None:
            detail = self._robot_detail(snapshot.robot)
            if failures:
                detail = "{}; {}".format(detail, "; ".join(failures))
        return HealthResult(
            name=name,
            status=status,
            critical=critical,
            detail=detail,
            failed_checks=failures,
            last_update=last_update,
            message_age=age,
            observed_rate=rate,
            metadata=[str(item) for item in definition.get("metadata", [])],
        )

    @staticmethod
    def _evaluate_robot(definition, robot, now):
        if robot is None:
            return [
                "robot_status:no_data",
                "robot_mode:no_data",
                "robot_error:no_data",
            ]

        failures = []
        status_max_age = float(definition.get("status_max_age_sec", 0.0))
        status_min_rate = float(definition.get("status_min_rate_hz", 0.0))
        if robot.status_last_time <= 0.0:
            failures.append("robot_status:no_data")
        else:
            status_age = max(0.0, float(now) - float(robot.status_last_time))
            if status_max_age > 0.0 and status_age > status_max_age:
                failures.append("robot_status:stale")
            if status_min_rate > 0.0 and robot.status_rate_hz < status_min_rate:
                failures.append("robot_status:rate")
            if not robot.is_connected:
                failures.append("robot:disconnected")

        mode_max_age = float(definition.get("mode_max_age_sec", 0.0))
        mode_is_allowed = False
        if robot.mode_error:
            failures.append("robot_mode:query_failed")
        elif robot.mode is None or robot.mode_last_time <= 0.0:
            failures.append("robot_mode:no_data")
        else:
            mode_age = max(0.0, float(now) - float(robot.mode_last_time))
            if mode_max_age > 0.0 and mode_age > mode_max_age:
                failures.append("robot_mode:stale")
            allowed_modes = set(int(mode) for mode in definition.get("allowed_modes", []))
            mode_is_allowed = not allowed_modes or int(robot.mode) in allowed_modes
            if not mode_is_allowed:
                failures.append("robot:mode:{}:not_allowed".format(robot.mode))

        # The bundled driver reports RobotStatus.is_enable only for idle
        # mode 5. Running and single-move modes 7/8 are also enabled states,
        # so a valid allowed mode is authoritative while the status flag is
        # false during motion.
        status_flag_exempt_modes = set(
            int(mode) for mode in definition.get("status_flag_exempt_modes", [7, 8])
        )
        if not robot.is_enabled and not (
            mode_is_allowed and robot.mode in status_flag_exempt_modes
        ):
            failures.append("robot:not_enabled")

        error_max_age = float(definition.get("error_max_age_sec", 0.0))
        if robot.error_error:
            failures.append("robot_error:query_failed")
        elif robot.error_last_time <= 0.0:
            failures.append("robot_error:no_data")
        else:
            error_age = max(0.0, float(now) - float(robot.error_last_time))
            if error_max_age > 0.0 and error_age > error_max_age:
                failures.append("robot_error:stale")
            if robot.error_ids:
                ids = ",".join(str(error_id) for error_id in robot.error_ids)
                failures.append("robot:alarm:{}".format(ids))
        return failures

    @staticmethod
    def _robot_detail(robot):
        if robot is None:
            return "robot status unavailable"
        mode = "unknown" if robot.mode is None else str(robot.mode)
        alarms = ",".join(str(error_id) for error_id in robot.error_ids) or "none"
        return "connected={} enabled={} mode={} alarms={}".format(
            robot.is_connected,
            robot.is_enabled,
            mode,
            alarms,
        )


def merge_failed_checks(results: Iterable[HealthResult]):
    checks = []
    for result in results:
        checks.extend("{}:{}".format(result.name, check) for check in result.failed_checks)
    return checks
