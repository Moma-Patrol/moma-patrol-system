#!/usr/bin/env python3
"""ROS adapter for the MOMA startup state machine and health evaluator."""

from collections import deque
import threading
import time

import rosgraph
import roslib.message
import rospy
import tf2_ros
import yaml
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from dobot_v4_bringup.msg import RobotStatus
from dobot_v4_bringup.srv import EnableRobot, GetErrorID, RobotMode

from moma_system_monitor.msg import ComponentHealth, StartupState
from moma_system_monitor.monitor_core import MonitorCore
from moma_system_monitor.srv import (
    BeginStage,
    BeginStageResponse,
    GetHealth,
    GetHealthResponse,
    WaitUntilReady,
    WaitUntilReadyResponse,
)


class TopicRuntime:
    def __init__(self):
        self.last_time = 0.0
        self.timestamps = deque(maxlen=30)
        self.frame_id = ""
        self.width = 0
        self.height = 0
        self.encoding = ""
        self.step = 0
        self.data_size = 0
        self.action_failure = ""
        self.action_failure_time = 0.0
        self.action_failure_signature = None

    def record(self, now, message=None, failure_statuses=()):
        self.last_time = now
        self.timestamps.append(now)
        header = getattr(message, "header", None)
        if header is not None:
            self.frame_id = str(getattr(header, "frame_id", ""))
        if hasattr(message, "width"):
            self.width = int(getattr(message, "width", 0) or 0)
            self.height = int(getattr(message, "height", 0) or 0)
            self.encoding = str(getattr(message, "encoding", "") or "")
            self.step = int(getattr(message, "step", 0) or 0)
            data = getattr(message, "data", None)
            try:
                self.data_size = len(data) if data is not None else 0
            except TypeError:
                self.data_size = 0
        failures = []
        for status in getattr(message, "status_list", []) or []:
            status_code = int(getattr(status, "status", -1))
            if status_code not in failure_statuses:
                continue
            goal_id = getattr(getattr(status, "goal_id", None), "id", "")
            status_text = str(getattr(status, "text", "") or "").strip()
            failures.append((str(goal_id), status_code, status_text))
        if failures:
            signature = tuple(failures)
            if signature != self.action_failure_signature:
                goal_id, status_code, status_text = failures[-1]
                self.action_failure = status_text or "status_{}".format(status_code)
                self.action_failure_time = float(now)
                self.action_failure_signature = signature

    def snapshot(self, now=None):
        from moma_system_monitor.health import TopicSnapshot

        rate_hz = 0.0
        if len(self.timestamps) >= 2:
            elapsed = self.timestamps[-1] - self.timestamps[0]
            if elapsed > 0.0:
                rate_hz = float(len(self.timestamps) - 1) / elapsed
        action_failure_age = 0.0
        if now is not None and self.action_failure_time > 0.0:
            action_failure_age = max(0.0, float(now) - self.action_failure_time)
        return TopicSnapshot(
            last_time=self.last_time,
            rate_hz=rate_hz,
            frame_id=self.frame_id,
            width=self.width,
            height=self.height,
            encoding=self.encoding,
            step=self.step,
            data_size=self.data_size,
            action_failure=self.action_failure,
            action_failure_age=action_failure_age,
        )


class RobotRuntime:
    def __init__(self):
        self.status = TopicRuntime()
        self.is_connected = False
        self.is_enabled = False
        self.mode = None
        self.mode_last_time = 0.0
        self.mode_error = ""
        self.error_ids = ()
        self.error_last_time = 0.0
        self.error_error = ""
        self.lock = threading.Lock()

    def record_status(self, message, now):
        with self.lock:
            self.status.record(now)
            self.is_connected = bool(message.is_connected)
            self.is_enabled = bool(message.is_enable)

    def record_mode(self, mode, now):
        with self.lock:
            self.mode = int(mode)
            self.mode_last_time = float(now)
            self.mode_error = ""

    def record_mode_error(self, error):
        with self.lock:
            self.mode_error = str(error)

    def record_errors(self, error_ids, now):
        with self.lock:
            self.error_ids = tuple(int(error_id) for error_id in error_ids)
            self.error_last_time = float(now)
            self.error_error = ""

    def record_error_query_error(self, error):
        with self.lock:
            self.error_error = str(error)

    def snapshot(self):
        from moma_system_monitor.health import RobotSnapshot

        with self.lock:
            status = self.status.snapshot()
            return RobotSnapshot(
                status_last_time=status.last_time,
                status_rate_hz=status.rate_hz,
                is_connected=self.is_connected,
                is_enabled=self.is_enabled,
                mode=self.mode,
                mode_last_time=self.mode_last_time,
                mode_error=self.mode_error,
                error_ids=self.error_ids,
                error_last_time=self.error_last_time,
                error_error=self.error_error,
            )


class TfRuntime:
    def __init__(self):
        self.last_stamp = None
        self.last_update = 0.0

    def observe(self, stamp, now):
        stamp = float(stamp)
        if self.last_stamp is None or stamp != self.last_stamp:
            self.last_stamp = stamp
            self.last_update = float(now)
        return self.last_update


class SystemMonitor:
    def __init__(self, config):
        self.config = config
        self.core = MonitorCore(config)
        self.master = rosgraph.Master("/moma_system_monitor")
        self.condition = threading.Condition()
        self.stage_started_ros_time = rospy.Time(0)
        self.topic_runtime = {}
        self.topic_definitions = {}
        self.subscribers = []
        self.robot_runtime = RobotRuntime()
        self.robot_status_topic = ""
        self.robot_mode_service = ""
        self.robot_error_service = ""
        self.robot_enable_service = ""
        self.robot_mode_proxy = None
        self.robot_error_proxy = None
        self.robot_enable_proxy = None
        self.robot_enable_last_attempt = 0.0
        self.robot_probe_lock = threading.Lock()
        self.robot_probe_inflight = False
        self.tf_runtime = {}
        self.tf_buffer = tf2_ros.Buffer(cache_time=rospy.Duration(30.0))
        self.tf_listener = tf2_ros.TransformListener(self.tf_buffer)

        self.startup_pub = rospy.Publisher(
            "/moma_system/startup_state", StartupState, queue_size=1, latch=True
        )
        self.component_pub = rospy.Publisher(
            "/moma_system/component_health", ComponentHealth, queue_size=20
        )
        self.diagnostics_pub = rospy.Publisher(
            "/moma_system/diagnostics", DiagnosticArray, queue_size=10
        )
        rospy.Service("/moma_system/begin_stage", BeginStage, self.begin_stage)
        rospy.Service("/moma_system/wait_until_ready", WaitUntilReady, self.wait_until_ready)
        rospy.Service("/moma_system/get_health", GetHealth, self.get_health)

        self._configure_topic_subscribers()
        self._configure_robot_monitor()
        hz = max(0.2, float(config.get("monitor_hz", 2.0)))
        self.timer = rospy.Timer(rospy.Duration(1.0 / hz), self._on_timer)

    def _configure_topic_subscribers(self):
        for definition in self.config.get("components", {}).values():
            for topic in definition.get("topics", []):
                name = topic["name"]
                if name in self.topic_runtime:
                    continue
                self.topic_runtime[name] = TopicRuntime()
                self.topic_definitions[name] = topic
                message_class = roslib.message.get_message_class(topic.get("type", ""))
                if message_class is None:
                    rospy.logwarn("Cannot resolve configured message type for %s", name)
                    continue
                self.subscribers.append(
                    rospy.Subscriber(
                        name,
                        message_class,
                        self._topic_callback,
                        callback_args=name,
                        queue_size=1,
                    )
                )

    def _configure_robot_monitor(self):
        definition = self.config.get("components", {}).get("robot", {})
        robot_config = definition.get("robot_status") or definition.get("robot")
        if not robot_config:
            return

        topics = robot_config.get("topics", [])
        if topics:
            self.robot_status_topic = topics[0]["name"]
            self.subscribers.append(
                rospy.Subscriber(
                    self.robot_status_topic,
                    RobotStatus,
                    self._robot_status_callback,
                    queue_size=1,
                )
            )
        self.robot_mode_service = robot_config.get(
            "mode_service", "/dobot_v4_bringup/srv/RobotMode"
        )
        self.robot_error_service = robot_config.get(
            "error_service", "/dobot_v4_bringup/srv/GetErrorID"
        )
        self.robot_enable_service = robot_config.get(
            "enable_service", "/dobot_v4_bringup/srv/EnableRobot"
        )
        self.robot_mode_proxy = rospy.ServiceProxy(self.robot_mode_service, RobotMode)
        self.robot_error_proxy = rospy.ServiceProxy(self.robot_error_service, GetErrorID)
        if robot_config.get("auto_enable", False):
            self.robot_enable_proxy = rospy.ServiceProxy(
                self.robot_enable_service, EnableRobot
            )

    def _robot_status_callback(self, message):
        self.robot_runtime.record_status(message, time.monotonic())

    def _start_robot_probe(self):
        if self.robot_mode_proxy is None or self.robot_error_proxy is None:
            return
        with self.robot_probe_lock:
            if self.robot_probe_inflight:
                return
            self.robot_probe_inflight = True
        worker = threading.Thread(
            target=self._probe_robot_controller,
            name="robot-controller-probe",
        )
        worker.daemon = True
        worker.start()

    def _probe_robot_controller(self):
        try:
            self._probe_robot_controller_once()
        finally:
            with self.robot_probe_lock:
                self.robot_probe_inflight = False

    def _probe_robot_controller_once(self):

        now = time.monotonic()
        try:
            rospy.wait_for_service(self.robot_mode_service, timeout=0.05)
            response = self.robot_mode_proxy()
            self.robot_runtime.record_mode(int(response.res), now)
        except Exception as exc:
            self.robot_runtime.record_mode_error(exc)

        try:
            rospy.wait_for_service(self.robot_error_service, timeout=0.05)
            response = self.robot_error_proxy()
            # res=0 才是有效报警查询；失败回执不可被当作急停解除或无报警。
            if int(response.res) != 0:
                raise RuntimeError("GetErrorID failed: res={}".format(response.res))
            self.robot_runtime.record_errors(response.error_id, now)
        except Exception as exc:
            self.robot_runtime.record_error_query_error(exc)

        self._auto_enable_robot_if_needed(now)

    def _auto_enable_robot_if_needed(self, now):
        definition = self.config.get("components", {}).get("robot", {})
        robot_config = definition.get("robot_status") or definition.get("robot") or {}
        if self.robot_enable_proxy is None or not robot_config.get("auto_enable", False):
            return

        from moma_system_monitor.health import should_auto_enable_robot

        retry_interval = float(robot_config.get("enable_retry_sec", 2.0))
        robot = self.robot_runtime.snapshot()
        if not should_auto_enable_robot(
            robot,
            now,
            status_max_age_sec=float(robot_config.get("status_max_age_sec", 3.0)),
            mode_max_age_sec=float(robot_config.get("mode_max_age_sec", 3.0)),
            error_max_age_sec=float(robot_config.get("error_max_age_sec", 3.0)),
            last_attempt=self.robot_enable_last_attempt,
            retry_interval_sec=retry_interval,
        ):
            return

        self.robot_enable_last_attempt = float(now)
        try:
            rospy.wait_for_service(self.robot_enable_service, timeout=0.05)
            response = self.robot_enable_proxy()
            result = int(response.res)
            if result == 0:
                rospy.loginfo_throttle(
                    5.0, "Auto enable requested for the disabled robot"
                )
            else:
                rospy.logwarn_throttle(
                    5.0, "Auto EnableRobot failed with response %s", result
                )
        except Exception as exc:
            rospy.logwarn_throttle(5.0, "Auto EnableRobot call failed: %s", exc)

    def _topic_callback(self, message, topic_name):
        now = time.monotonic()
        with self.condition:
            definition = self.topic_definitions.get(topic_name, {})
            failure_statuses = tuple(
                int(status)
                for status in definition.get("action_failure_statuses", [])
            )
            self.topic_runtime[topic_name].record(
                now,
                message=message,
                failure_statuses=failure_statuses,
            )
            self.condition.notify_all()

    def _read_graph(self):
        from moma_system_monitor.health import ComponentSnapshot, probe_http

        self._start_robot_probe()
        try:
            publishers, subscribers, services = self.master.getSystemState()
            known_nodes = set()
            published_topics = set()
            service_names = set()
            for topic, nodes in publishers:
                published_topics.add(topic)
                known_nodes.update(nodes)
            for _, nodes in subscribers:
                known_nodes.update(nodes)
            for service, nodes in services:
                service_names.add(service)
                known_nodes.update(nodes)
            master_available = True
        except Exception as exc:
            rospy.logwarn_throttle(10.0, "ROS graph unavailable: %s", exc)
            known_nodes = set()
            published_topics = set()
            service_names = set()
            master_available = False

        snapshots = {}
        for name, definition in self.config.get("components", {}).items():
            topic_snapshots = {
                topic["name"]: self.topic_runtime[topic["name"]].snapshot(time.monotonic())
                for topic in definition.get("topics", [])
                if topic["name"] in self.topic_runtime
            }
            http_snapshots = {}
            for check in definition.get("http_checks", []):
                check_name = str(check.get("name") or check.get("url") or "unnamed")
                http_snapshots[check_name] = probe_http(
                    check.get("url", ""),
                    check.get("timeout_sec", 2.0),
                )
            actions = {
                action
                for action in definition.get("actions", [])
                if action.rstrip("/") + "/status" in published_topics
            }
            tfs = set()
            tf_last_times = {}
            for tf in definition.get("tf", []):
                pair = (tf["parent"], tf["child"])
                try:
                    transform = self.tf_buffer.lookup_transform(
                        tf["parent"],
                        tf["child"],
                        rospy.Time(0),
                        rospy.Duration(0.0),
                    )
                    runtime = self.tf_runtime.setdefault(pair, TfRuntime())
                    last_update = runtime.observe(
                        transform.header.stamp.to_sec(), time.monotonic()
                    )
                    if last_update > 0.0:
                        tfs.add(pair)
                        tf_last_times[pair] = last_update
                except Exception:
                    pass
            snapshots[name] = ComponentSnapshot(
                master_available=master_available,
                nodes=known_nodes,
                topics=topic_snapshots,
                services=service_names,
                actions=actions,
                tfs=tfs,
                tf_last_times=tf_last_times,
                http=http_snapshots,
                robot=self.robot_runtime.snapshot() if name == "robot" else None,
            )
        return snapshots

    def _on_timer(self, _event):
        now = time.monotonic()
        snapshots = self._read_graph()
        with self.condition:
            if self.core.controller.current_stage_id:
                state, _, _ = self.core.wait_snapshot(snapshots, now)
            else:
                self.core.evaluate_all(snapshots, now)
                state = self.core.startup_state
            self._publish_state(state)
            self._publish_components()
            self._publish_diagnostics()
            self.condition.notify_all()

    def begin_stage(self, request):
        with self.condition:
            state = self.core.begin_stage(request.stage_id, time.monotonic())
            accepted = state.status != "FAILED"
            if accepted:
                self.stage_started_ros_time = rospy.Time.now()
            self._publish_state(state)
            self.condition.notify_all()
        return BeginStageResponse(accepted=accepted, message=state.error or state.stage_name)

    def wait_until_ready(self, request):
        timeout = float(request.timeout_sec)
        if timeout <= 0.0:
            timeout = self._stage_timeout(request.stage_id)
        deadline = time.monotonic() + timeout

        with self.condition:
            while not rospy.is_shutdown():
                state = self.core.startup_state
                if state.stage_id != request.stage_id:
                    return WaitUntilReadyResponse(
                        ready=False,
                        message="requested stage is not active: {}".format(request.stage_id),
                        failed_checks=list(state.failed_checks),
                    )
                if state.status in ("READY", "HEALTHY"):
                    return WaitUntilReadyResponse(
                        ready=True,
                        message="stage ready: {}".format(request.stage_id),
                        failed_checks=[],
                    )
                if state.status == "FAILED":
                    return WaitUntilReadyResponse(
                        ready=False,
                        message=state.error or "stage failed",
                        failed_checks=list(state.failed_checks),
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return WaitUntilReadyResponse(
                        ready=False,
                        message="wait timeout: {}".format(request.stage_id),
                        failed_checks=list(state.failed_checks),
                    )
                self.condition.wait(timeout=min(remaining, 0.5))

        return WaitUntilReadyResponse(False, "ROS shutdown", [])

    def get_health(self, _request):
        response = GetHealthResponse()
        self._fill_startup_message(response.startup_state, self.core.startup_state)
        response.components = list(self._component_messages())
        return response

    def _stage_timeout(self, stage_id):
        for stage in self.config.get("stages", []):
            if stage.get("id") == stage_id:
                return float(stage.get("timeout_sec", 60.0))
        return 60.0

    def _publish_state(self, state):
        message = StartupState()
        self._fill_startup_message(message, state)
        self.startup_pub.publish(message)

    def _fill_startup_message(self, message, state):
        message.status = getattr(StartupState, state.status, StartupState.FAILED)
        message.stage_index = state.stage_index
        message.stage_total = state.stage_total
        message.stage_id = state.stage_id
        message.stage_name = state.stage_name
        message.progress = state.progress
        message.stage_started_at = self.stage_started_ros_time
        message.waiting_for = state.waiting_for
        message.error = state.error

    def _component_messages(self):
        messages = []
        for result in self.core.component_results.values():
            message = ComponentHealth()
            message.name = result.name
            message.status = getattr(ComponentHealth, result.status, ComponentHealth.FAILED)
            message.critical = result.critical
            message.detail = result.detail
            message.failed_checks = list(result.failed_checks)
            if result.last_update > 0.0:
                message.last_update = rospy.Time.now() - rospy.Duration(result.message_age)
            else:
                message.last_update = rospy.Time(0)
            message.message_age = result.message_age
            message.observed_rate = result.observed_rate
            message.metadata = list(result.metadata)
            messages.append(message)
        return messages

    def _publish_components(self):
        for message in self._component_messages():
            self.component_pub.publish(message)

    def _publish_diagnostics(self):
        array = DiagnosticArray()
        array.header.stamp = rospy.Time.now()
        for result in self.core.component_results.values():
            status = DiagnosticStatus()
            status.name = result.name
            status.level = 0 if result.status == "HEALTHY" else (1 if result.status == "DEGRADED" else 2)
            status.message = result.detail
            status.values = [KeyValue(key="status", value=result.status)]
            status.values.extend(KeyValue(key="check", value=check) for check in result.failed_checks)
            array.status.append(status)
        self.diagnostics_pub.publish(array)


def main():
    rospy.init_node("moma_system_monitor")
    config_path = rospy.get_param("~config")
    with open(config_path, "r") as config_file:
        config = yaml.safe_load(config_file) or {}
    SystemMonitor(config)
    rospy.loginfo("moma_system_monitor is ready")
    rospy.spin()


if __name__ == "__main__":
    main()
