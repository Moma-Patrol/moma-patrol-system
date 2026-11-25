#!/usr/bin/env python3
"""Read existing feedback and publish single-robot runtime audio events."""
import json
import threading
import time

import rospy
import yaml
from actionlib_msgs.msg import GoalStatusArray
from dobot_v4_bringup.msg import RobotStatus
from move_base_msgs.msg import MoveBaseActionGoal
from sensor_msgs.msg import Joy
from std_msgs.msg import Bool, String

from moma_system_monitor.runtime_audio import RuntimeAudio, network_connected
from moma_system_monitor.msg import StartupState


class RuntimeAudioNode:
    def __init__(self):
        with open(rospy.get_param("~config"), encoding="utf-8") as stream:
            config = yaml.safe_load(stream) or {}
        self.config = config
        self.lock = threading.RLock()
        self.pending_events = {}
        self.events = rospy.Publisher("/moma_system/patrol_audio_event", String, queue_size=30)
        self.network_pub = rospy.Publisher("/moma_system/network_state", Bool, queue_size=1, latch=True)
        # 验证完成前默认禁止上传，不能沿用“任意网络已连接”的旧状态。
        self.network_pub.publish(Bool(data=False))
        self.logic = RuntimeAudio(self.emit, joy_startup=float(config.get("joy_startup_seconds", 5)),
                                  joy_timeout=float(config.get("joy_timeout_seconds", 2)),
                                  network_samples=int(config.get("network_stable_samples", 2)))
        self.subs = [
            rospy.Subscriber("/moma_system/startup_state", StartupState, self.startup, queue_size=10),
            rospy.Subscriber(config.get("navigation_goal_topic", "/move_base/goal"),
                             MoveBaseActionGoal, self.navigation_goal, queue_size=30),
            rospy.Subscriber(config.get("navigation_status_topic", "/move_base/status"),
                             GoalStatusArray, self.navigation_status, queue_size=30),
            rospy.Subscriber(config.get("joy_topic", "/joy_teleop/joy"), Joy, self.joy, queue_size=10),
            rospy.Subscriber("/dobot_v4_bringup/msg/RobotStatus", RobotStatus, self.arm_connection, queue_size=1),
            rospy.Subscriber("/dobot_v4_bringup/msg/FeedInfo", String, self.arm_feedback, queue_size=1),
            rospy.Subscriber("/moma_system/upload_state", String, self.upload_state, queue_size=1),
            rospy.Subscriber("/moma_system/patrol_audio_event", String, self.patrol_event, queue_size=30),
            rospy.Subscriber("/moma_system/audio_event_ack", String, self.ack, queue_size=30),
        ]
        self.timer = rospy.Timer(rospy.Duration(0.2), self.tick)
        self.network_timer = None
        if rospy.get_param("~monitor_network", True):
            self.network_timer = rospy.Timer(rospy.Duration(float(config.get("network_poll_seconds", 2))), self.poll_network)

    def emit(self, payload):
        self.pending_events[payload["event_id"]] = (payload, -10.0)

    def ack(self, msg):
        with self.lock:
            self.pending_events.pop(msg.data, None)

    def joy(self, msg):
        with self.lock:
            self.logic.joy(msg.axes, msg.buttons)

    def startup(self, msg):
        with self.lock:
            self.logic.startup(msg.stage_id, msg.status)
            if msg.stage_id == "environment":
                # Do not resend unacknowledged joystick events from an earlier startup.
                self.pending_events = {key: value for key, value in self.pending_events.items()
                                       if value[0].get("event") not in ("joy_connected", "joy_failed")}

    def navigation_goal(self, msg):
        with self.lock:
            self.logic.navigation_goal(msg.goal_id.id, msg.goal_id.stamp.to_nsec())

    def navigation_status(self, msg):
        with self.lock:
            self.logic.navigation_status([(item.goal_id.id, item.goal_id.stamp.to_nsec(), item.status)
                                          for item in msg.status_list])

    def arm_connection(self, msg):
        with self.lock:
            self.logic.arm_connection(msg.is_connected)

    def json_callback(self, msg, callback):
        try:
            value = json.loads(msg.data)
            if isinstance(value, dict):
                with self.lock:
                    callback(value)
        except (TypeError, ValueError) as exc:
            rospy.logwarn_throttle(5, "Runtime audio input ignored: %s", exc)

    def arm_feedback(self, msg):
        self.json_callback(msg, self.logic.arm_feedback)

    def upload_state(self, msg):
        self.json_callback(msg, self.logic.upload_state)

    def patrol_event(self, msg):
        self.json_callback(msg, self.logic.patrol_event)

    def tick(self, _event):
        with self.lock:
            self.logic.tick()
            for key, (payload, last_sent) in list(self.pending_events.items()):
                now = time.monotonic()
                if now - last_sent >= 3 and self.events.get_num_connections():
                    self.events.publish(String(data=json.dumps(payload, ensure_ascii=False)))
                    self.pending_events[key] = (payload, now)

    def poll_network(self, _event):
        try:
            state = network_connected(self.config.get("network_interface", "wlp3s0"),
                                      required_ssid=self.config.get("required_ssid", "JXXT"))
            if state is None:
                rospy.logwarn_throttle(30, "Cannot read upload network interface state")
            with self.lock:
                self.logic.network(state)
                # 非目标网络/无法验证立即暂停；恢复时需要连续验证通过。
                ready = (state is True and self.logic.network_state is True
                         and self.logic.network_count >= self.logic.network_samples)
                self.network_pub.publish(Bool(data=ready))
        except Exception as exc:
            with self.lock:
                self.logic.network(None)
                self.network_pub.publish(Bool(data=False))
            rospy.logwarn_throttle(30, "Network state unavailable: %s", exc)


if __name__ == "__main__":
    rospy.init_node("moma_runtime_audio")
    RuntimeAudioNode()
    rospy.spin()
