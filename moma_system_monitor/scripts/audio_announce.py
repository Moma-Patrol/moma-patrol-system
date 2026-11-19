#!/usr/bin/env python3
"""Play one queued audio announcement for each startup state change."""

from collections import deque
import threading

import rospy
import yaml

from moma_system_monitor.msg import StartupState
from moma_system_monitor.audio_logic import select_audio
from robot_audio_player.srv import GetAudioStatus, PlayOnce


class AudioAnnouncer:
    def __init__(self):
        config_path = rospy.get_param("~config", "")
        self.config = self._load_config(config_path)
        self.stage_files = self.config.get("stage_files", {}) or {}
        self.ready_file = self.config.get("ready_file", "")
        self.failed_file = self.config.get("failed_file", "")
        self._last_key = None
        self._queue = deque()
        self._queued_keys = set()
        self._condition = threading.Condition()
        self._shutting_down = False

        rospy.loginfo("Waiting for robot audio services")
        rospy.wait_for_service("/audio/play_once")
        rospy.wait_for_service("/audio/status")
        self.play_once = rospy.ServiceProxy("/audio/play_once", PlayOnce)
        self.audio_status = rospy.ServiceProxy("/audio/status", GetAudioStatus)
        self.subscription = rospy.Subscriber(
            "/moma_system/startup_state",
            StartupState,
            self._startup_callback,
            queue_size=1,
        )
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
        stage_id = str(message.stage_id or "")
        status = int(message.status)
        file_path, key = select_audio(
            stage_id,
            status,
            self.stage_files,
            self.ready_file,
            self.failed_file,
        )

        if not file_path or key == self._last_key:
            return
        with self._condition:
            if key in self._queued_keys:
                return
            self._queue.append((file_path, key))
            self._queued_keys.add(key)
            self._last_key = key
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

            while not self._shutting_down and not rospy.is_shutdown():
                try:
                    played = self.play_once(file_path)
                    if not played.accepted:
                        rospy.logwarn_throttle(
                            5.0,
                            "Audio announcement waiting for player: %s",
                            played.message,
                        )
                        rospy.sleep(0.2)
                        continue
                    rospy.loginfo("Audio announcement: %s (%s)", key, file_path)
                    self._wait_for_completion(played.task_id)
                    break
                except (rospy.ServiceException, rospy.ROSException) as exc:
                    rospy.logwarn_throttle(
                        5.0, "Audio announcement unavailable: %s", exc
                    )
                    rospy.sleep(0.2)

    def _wait_for_completion(self, task_id):
        while not self._shutting_down and not rospy.is_shutdown():
            try:
                status = self.audio_status(task_id)
                if not status.found or status.state in ("FINISHED", "FAILED", "STOPPED"):
                    return
            except (rospy.ServiceException, rospy.ROSException) as exc:
                rospy.logwarn_throttle(5.0, "Audio status unavailable: %s", exc)
            rospy.sleep(0.1)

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
