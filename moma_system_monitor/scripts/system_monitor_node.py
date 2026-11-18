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

    def record(self, now):
        self.last_time = now
        self.timestamps.append(now)

    def snapshot(self):
        from moma_system_monitor.health import TopicSnapshot

        rate_hz = 0.0
        if len(self.timestamps) >= 2:
            elapsed = self.timestamps[-1] - self.timestamps[0]
            if elapsed > 0.0:
                rate_hz = float(len(self.timestamps) - 1) / elapsed
        return TopicSnapshot(last_time=self.last_time, rate_hz=rate_hz)


class SystemMonitor:
    def __init__(self, config):
        self.config = config
        self.core = MonitorCore(config)
        self.master = rosgraph.Master("/moma_system_monitor")
        self.condition = threading.Condition()
        self.stage_started_ros_time = rospy.Time(0)
        self.topic_runtime = {}
        self.subscribers = []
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
        hz = max(0.2, float(config.get("monitor_hz", 2.0)))
        self.timer = rospy.Timer(rospy.Duration(1.0 / hz), self._on_timer)

    def _configure_topic_subscribers(self):
        for definition in self.config.get("components", {}).values():
            for topic in definition.get("topics", []):
                name = topic["name"]
                if name in self.topic_runtime:
                    continue
                self.topic_runtime[name] = TopicRuntime()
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

    def _topic_callback(self, message, topic_name):
        now = time.monotonic()
        with self.condition:
            self.topic_runtime[topic_name].record(now)
            self.condition.notify_all()

    def _read_graph(self):
        from moma_system_monitor.health import ComponentSnapshot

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
                topic["name"]: self.topic_runtime[topic["name"]].snapshot()
                for topic in definition.get("topics", [])
                if topic["name"] in self.topic_runtime
            }
            actions = {
                action
                for action in definition.get("actions", [])
                if action.rstrip("/") + "/status" in published_topics
            }
            tfs = set()
            for tf in definition.get("tf", []):
                try:
                    if self.tf_buffer.can_transform(
                        tf["parent"], tf["child"], rospy.Time(0), rospy.Duration(0.0)
                    ):
                        tfs.add((tf["parent"], tf["child"]))
                except Exception:
                    pass
            snapshots[name] = ComponentSnapshot(
                master_available=master_available,
                nodes=known_nodes,
                topics=topic_snapshots,
                services=service_names,
                actions=actions,
                tfs=tfs,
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
