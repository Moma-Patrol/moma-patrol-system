#!/usr/bin/env python3
"""将系统健康状态、开机状态和巡检事件转为单次语音播报。"""

from collections import OrderedDict, deque
import json
import threading
import time

import rospy
import yaml

from moma_system_monitor.msg import ComponentHealth, StartupState
from moma_system_monitor.audio_logic import (
    RecoveryEdges, parse_robot_alarm_ids, parse_travel_error_codes, select_audio,
)
from robot_audio_player.srv import GetAudioStatus, PlayOnce
from moma_system_monitor.startup import STAGES
from std_msgs.msg import Empty, Int32, String


PATROL_EVENTS = {
    "mode_select", "mode_query_under", "mode_query_sizhou",
    "mode_switch_under", "mode_switch_sizhou", "mode_failed",
    "patrol_received", "patrol_arrived", "patrol_completed", "navigation_aborted", "arm_working",
    "navigation_recovered", "joy_connected", "joy_failed", "network_connected",
    "network_disconnected", "network_cached", "network_upload_resumed", "upload_completed",
}

# 复用 monitor 的结构化检查结果。深度相机检查彩色与深度数据。
FAULT_RULES = {
    "realsense": ("sensors", "realsense_failed", (
        "topic:/camera/color/image_raw:no_data",
        "topic:/camera/color/image_raw:stale",
        "topic:/camera/color/image_raw:rate",
    )),
    "livox": ("sensors", "livox_failed", (
        "topic:/livox/lidar:no_data", "topic:/livox/lidar:stale",
    )),
    "mvs": ("sensors", "mvs_failed", (
        "node:/camera_stream_node:missing",
        "topic:/camera/image_raw:no_data", "topic:/camera/image_raw:stale",
        "topic:/camera/image_raw:rate",
    )),
    "localization_tf": ("localization", "localization_tf_failed", (
        "tf:map->body:missing", "tf:map->body:no_data", "tf:map->body:stale",
    )),
    "base_driver": ("base_driver", "base_driver_failed", (
        "topic:/odom:no_data", "topic:/odom:stale", "topic:/odom:rate",
    )),
}


# ComponentHealth groups several ROS nodes in one message. Track each node separately.
NODE_FAULT_RULES = {
    "fast_lio": ("localization", {"/laserMapping": "laser_mapping_node_failed"}),
    "global_localization": ("localization", {
        "/global_localization": "global_localization_node_failed",
        "/transform_fusion": "transform_fusion_node_failed",
    }),
    "navigation": ("navigation_robot", {
        "/move_base": "move_base_node_failed",
        "/project_body_to_map_2d": "project_body_to_map_2d_node_failed",
    }),
    "http_bridge": ("application", {
        "/http_ros_flask_node": "http_ros_flask_node_failed",
        "/http_ros_worker_node": "http_ros_worker_node_failed",
    }),
    "patrol_dependencies": ("patrol", {"/patrol_node": "patrol_node_failed"}),
}


class AudioAnnouncer:
    def __init__(self):
        config_path = rospy.get_param("~config", "")
        self.config = self._load_config(config_path)
        self.stage_files = self.config.get("stage_files", {}) or {}
        self.ready_file = self.config.get("ready_file", "")
        self.failed_file = self.config.get("failed_file", "")
        self.event_files = self.config.get("event_files", {}) or {}
        self.startup_grace = float(self.config.get("startup_grace_seconds", 5.0))
        self.battery_max_gap = float(self.config.get("battery_max_gap_seconds", 2.0))
        samples = self.config.get('recovery_samples', 2)
        self.node_audio = {
            node: RecoveryEdges(event, None, samples)
            for _, nodes in NODE_FAULT_RULES.values()
            for node, event in nodes.items()
        }
        self._node_grace_until = {}
        self.fault_audio = {
            name: RecoveryEdges(event, event.replace('_failed', '_recovered'), samples)
            for name, (_stage, event, _checks) in FAULT_RULES.items()
        }
        self.emergency_audio = {
            name: RecoveryEdges(name, name + '_released', samples)
            for name in ('base_emergency_stop', 'arm_emergency_stop')
        }
        self.battery_good_samples = 0
        self.recovery_samples = max(1, int(samples))
        self.playback_timeout = max(1.0, float(self.config.get('playback_timeout_seconds', 120)))
        self.playback_retry_seconds = max(0.1, float(self.config.get('playback_retry_seconds', 1)))
        self._last_key = None
        self._queue = deque()
        self._queued_keys = set()
        self._condition = threading.Condition()
        self._shutting_down = False
        self._stage = None
        self._stage_since = None
        self._base_ready = False
        self._localization_ready = False
        self._startup_announced = set()
        # 独立记录急停边沿，不因启动阶段重置而对持续按下的急停重复播报。
        self._emergency_sequence = 0
        self._last_battery_at = None
        self._low_battery_since = None
        self._low_battery_announced = False
        self._patrol_events_seen = OrderedDict()
        self._mode_audio_enabled = False

        rospy.loginfo("Waiting for robot audio services")
        rospy.wait_for_service("/audio/play_once")
        rospy.wait_for_service("/audio/status")
        self.play_once = rospy.ServiceProxy("/audio/play_once", PlayOnce)
        self.audio_status = rospy.ServiceProxy("/audio/status", GetAudioStatus)
        self.event_ack_pub = rospy.Publisher("/moma_system/audio_event_ack", String, queue_size=30)
        self.startup_ready_pub = rospy.Publisher("~startup_ready", Empty, queue_size=1, latch=True)
        self.waiting_pub = rospy.Publisher('/patrol/waiting_audio_done', String, queue_size=1, latch=True)
        self.subscriptions = [
            rospy.Subscriber("/moma_system/startup_state", StartupState, self._startup_callback, queue_size=10),
            rospy.Subscriber("/moma_system/component_health", ComponentHealth, self._component_callback, queue_size=30),
            rospy.Subscriber("/battery", Int32, self._battery_callback, queue_size=10),
            rospy.Subscriber("/travel/error_code", String, self._travel_error_callback, queue_size=10),
            rospy.Subscriber("/moma_system/patrol_audio_event", String, self._patrol_callback, queue_size=30),
        ]
        self._worker = threading.Thread(
            target=self._playback_worker,
            name="audio-announcement-worker",
            daemon=True,
        )
        self._worker.start()
        rospy.on_shutdown(self._shutdown)
        rospy.loginfo("Audio announcer is ready")

    @staticmethod
    def _load_config(path):
        if not path:
            return {}
        with open(path, "r") as stream:
            value = yaml.safe_load(stream) or {}
        if not isinstance(value, dict):
            raise ValueError("audio announce config must be a mapping")
        return value

    def _startup_callback(self, message):
        with self._condition:
            previous = self._stage
            if previous is None or (
                message.stage_id, message.stage_started_at
            ) != (previous.stage_id, previous.stage_started_at):
                self._stage_since = time.monotonic()
                if message.stage_id == "environment":
                    self._cancel_mode_audio()
                    self._node_grace_until.clear()
                    for edges in self.node_audio.values():
                        edges.reset()
                    self._base_ready = False
                    self._localization_ready = False
                    self._startup_announced.clear()
                    for edges in self.fault_audio.values():
                        edges.reset()
                    self._last_key = None
                if message.stage_id == 'localization':
                    self._localization_ready = False
                self._node_grace_until[message.stage_id] = self._stage_since + self.startup_grace
            self._stage = message
            if previous is None:
                self.startup_ready_pub.publish(Empty())
            stage_id, status = message.stage_id, message.status
            ready = status in (StartupState.READY, StartupState.HEALTHY)
            failed = status == StartupState.FAILED
            if failed and (previous is None or previous.status != status):
                self._cancel_mode_audio()
            specific_failure = ""
            if stage_id == "localization":
                if ready:
                    self._localization_ready = True
                    self._startup_event('localization_ready')
                elif status == StartupState.WAITING:
                    if 'initial_pose:topic:/initialpose:no_data' in message.waiting_for:
                        self._startup_event('localization_wait_initial_pose')
                    elif 'localization_result:topic:/map_to_odom:no_data' in message.waiting_for:
                        self._startup_event('localization_wait_match')
                elif failed:
                    specific_failure = 'localization_failed'
            if stage_id == "base_driver":
                if ready:
                    self._base_ready = True
                    self._startup_event("base_driver_init_ready")
                elif failed:
                    specific_failure = "base_driver_init_failed"

            # 具体失败原因有自己的语音时，避免再重复播一次通用启动失败。
            if specific_failure and self.event_files.get(specific_failure):
                self._startup_event(specific_failure)
                return
            file_path, key = select_audio(
                stage_id, status, self.stage_files, self.ready_file, self.failed_file
            )
            if file_path and key != self._last_key:
                self._last_key = key
                self._enqueue(file_path, key)

    def _startup_event(self, event):
        if event not in self._startup_announced:
            self._startup_announced.add(event)
            self._emit(event, ("startup", event))

    def _check_node_audio(self, name, checks):
        stage, nodes = NODE_FAULT_RULES[name]
        with self._condition:
            if self._stage is None or self._stage.stage_id not in STAGES:
                return
            if STAGES.index(self._stage.stage_id) < STAGES.index(stage):
                return
            # A noncritical stage can advance before its nodes have registered.
            if time.monotonic() < self._node_grace_until.get(stage, 0.0):
                return
            for node in nodes:
                edges = self.node_audio[node]
                if "ros_master:unavailable" in checks:
                    edges.observe(None)
                    continue
                event = edges.observe("node:{}:missing".format(node) in checks)
                if event:
                    self._emit(event, ("node", node, time.monotonic_ns()))

    def _component_callback(self, message):
        name = message.name
        checks = set(message.failed_checks)
        if name in NODE_FAULT_RULES:
            self._check_node_audio(name, checks)
        if name == 'robot':
            # Only arm emergency-stop announcements remain; ignore other alarm IDs.
            alarm_ids = parse_robot_alarm_ids(checks)
            with self._condition:
                if alarm_ids is None:
                    self.emergency_audio['arm_emergency_stop'].observe(None)
                    return
                self._update_emergency('arm_emergency_stop', 1537 in alarm_ids)
            return
        if name not in FAULT_RULES:
            return
        stage, _event, predicates = FAULT_RULES[name]
        # Sensor health must include node, image validity and rate failures too.
        fault = bool(checks) if name in ('livox', 'realsense', 'mvs') else not checks.isdisjoint(predicates)
        with self._condition:
            if self._stage is None or self._stage.stage_id not in STAGES:
                return
            current, required = STAGES.index(self._stage.stage_id), STAGES.index(stage)
            if current < required:
                return
            if name == 'localization_tf' and not (self._localization_ready or current > required):
                return
            if name == 'base_driver' and not (self._base_ready or current > required):
                return
            if (fault and current == required and self._stage.status == StartupState.WAITING
                    and time.monotonic() - self._stage_since < self.startup_grace):
                return
            healthy = not checks and message.status in (ComponentHealth.READY, ComponentHealth.HEALTHY)
            event = self.fault_audio[name].observe(True if fault else False if healthy else None)
            if event:
                self._emit(event, ('component', name, event, time.monotonic_ns()))

    def _travel_error_callback(self, message):
        codes = parse_travel_error_codes(message.data)
        self._update_emergency('base_emergency_stop', None if codes is None else 0x5442 in codes)

    def _update_emergency(self, event, active):
        with self._condition:
            # Invalid/missing input never clears an emergency; two valid clears do.
            change = self.emergency_audio[event].observe(active)
            if change:
                self._emergency_sequence += 1
                self._emit(change, ('emergency', change, self._emergency_sequence))

    def _battery_callback(self, message):
        with self._condition:
            now = time.monotonic()
            if self._last_battery_at is None or now - self._last_battery_at > self.battery_max_gap:
                self._low_battery_since = None
                self.battery_good_samples = 0
            if not 0 <= message.data <= 100:
                self._last_battery_at = self._low_battery_since = None
                self.battery_good_samples = 0
                return
            self._last_battery_at = now
            if message.data >= 5:
                self._low_battery_since = None
                if self._low_battery_announced:
                    self.battery_good_samples += 1
                    if self.battery_good_samples >= self.recovery_samples:
                        self._low_battery_announced = False
                        self.battery_good_samples = 0
                        self._emit('battery_recovered', ('battery-recovered', time.monotonic_ns()))
            else:
                self.battery_good_samples = 0
                if self._low_battery_since is None:
                    self._low_battery_since = now
                elif not self._low_battery_announced and now - self._low_battery_since >= 10:
                    self._low_battery_announced = True
                    self._emit('battery_low', ('battery', self._low_battery_since))

    def _patrol_callback(self, message):
        try:
            data = json.loads(message.data)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        event, event_id = data.get("event"), data.get("event_id")
        if (not isinstance(event, str) or event not in PATROL_EVENTS
                or not isinstance(event_id, str) or not event_id):
            return
        with self._condition:
            if not self.event_files.get(event):
                return
            if event_id in self._patrol_events_seen:
                self._ack_event(event_id)
                return
            self._patrol_events_seen[event_id] = None
            if len(self._patrol_events_seen) > 256:
                self._patrol_events_seen.popitem(last=False)
            if event == 'patrol_received':
                self._cancel_mode_audio()
            kind = 'mode' if event.startswith('mode_') else 'patrol'
            self._emit(event, (kind, event_id))
            self._ack_event(event_id)

    def _cancel_mode_audio(self):
        # 播放线程会跳过排队或等待重试的模式提示，保留任务与告警播报。
        self._mode_audio_enabled = False
        self.waiting_pub.publish(String(data=''))

    def _after_playback(self, file_path, key):
        # 两段原录音的末尾均有“等待任务下发”。以实际播放结束为准。
        if key == ('complete', 'ready'):
            run_id = 'startup'
        elif key[0] == 'patrol' and file_path == self.event_files.get('patrol_completed'):
            run_id = key[1].split(':', 1)[0]
        else:
            return
        self._mode_audio_enabled = True
        self.waiting_pub.publish(String(data=run_id))

    def _ack_event(self, event_id):
        publisher = getattr(self, "event_ack_pub", None)
        if publisher is not None:
            publisher.publish(String(data=event_id))

    def _emit(self, event, key):
        file_path = self.event_files.get(event, "")
        if file_path:
            self._enqueue(file_path, key)

    def _enqueue(self, file_path, key):
        # 所有回调持有 condition 锁，播放器在独立线程消费，避免阻塞巡检。
        if key not in self._queued_keys:
            self._queue.append((file_path, key))
            self._queued_keys.add(key)
            self._condition.notify()

    def _playback_worker(self):
        while not rospy.is_shutdown():
            with self._condition:
                while not self._queue and not self._shutting_down:
                    self._condition.wait(timeout=0.2)
                if self._shutting_down:
                    return
                file_path, key = self._queue.popleft()
                self._queued_keys.discard(key)

            deadline = time.monotonic() + self.playback_timeout
            failures = 0
            while not self._shutting_down and not rospy.is_shutdown() and time.monotonic() < deadline:
                if key[0] == 'mode' and not self._mode_audio_enabled:
                    break
                try:
                    played = self.play_once(file_path)
                    if not played.accepted:
                        rospy.logwarn_throttle(5.0, 'Audio player not accepting announcement: %s', played.message)
                        rospy.sleep(self.playback_retry_seconds)
                        continue
                    if self._wait_for_completion(played.task_id, deadline):
                        self._after_playback(file_path, key)
                        break
                    failures += 1
                    if failures >= 2:
                        rospy.logerr('Audio playback failed twice; skipping announcement: %s', file_path)
                        break
                except (rospy.ServiceException, rospy.ROSException) as exc:
                    rospy.logwarn_throttle(5.0, 'Audio announcement unavailable: %s', exc)
                rospy.sleep(self.playback_retry_seconds)
            else:
                if not self._shutting_down and not rospy.is_shutdown():
                    rospy.logerr('Audio announcement timed out: %s', file_path)

    def _wait_for_completion(self, task_id, deadline):
        while not self._shutting_down and not rospy.is_shutdown() and time.monotonic() < deadline:
            try:
                status = self.audio_status(task_id)
                if not status.found:
                    return False
                if status.state == 'FINISHED':
                    return True
                if status.state in ('FAILED', 'STOPPED'):
                    return False
            except (rospy.ServiceException, rospy.ROSException) as exc:
                rospy.logwarn_throttle(5.0, 'Audio status unavailable: %s', exc)
            rospy.sleep(0.1)
        return False

    def _shutdown(self):
        with self._condition:
            self._shutting_down = True
            self._condition.notify_all()


def main():
    rospy.init_node("audio_announce")
    AudioAnnouncer()
    rospy.spin()


if __name__ == "__main__":
    main()
