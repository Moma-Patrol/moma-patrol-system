#!/usr/bin/env python3
"""Play short audio cues when the deterministic startup stage changes."""

import threading

import rospy
import yaml

from moma_system_monitor.msg import StartupState
from robot_audio_player.srv import PlayAudio, SelectAudioFile, StopAudio


class AudioAnnouncer:
    def __init__(self):
        config_path = rospy.get_param("~config", "")
        self.config = self._load_config(config_path)
        self.duration = max(
            0.1, float(self.config.get("announce_duration_sec", 1.0))
        )
        self.stage_files = self.config.get("stage_files", {}) or {}
        self.ready_file = self.config.get("ready_file", "")
        self.failed_file = self.config.get("failed_file", "")
        self._last_key = None
        self._stop_timer = None
        self._lock = threading.Lock()

        rospy.loginfo("Waiting for robot audio services")
        rospy.wait_for_service("/audio/select")
        rospy.wait_for_service("/audio/play")
        rospy.wait_for_service("/audio/stop")
        self.select_audio = rospy.ServiceProxy("/audio/select", SelectAudioFile)
        self.play_audio = rospy.ServiceProxy("/audio/play", PlayAudio)
        self.stop_audio = rospy.ServiceProxy("/audio/stop", StopAudio)
        self.subscription = rospy.Subscriber(
            "/moma_system/startup_state",
            StartupState,
            self._startup_callback,
            queue_size=1,
        )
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
        if status in (StartupState.STARTING, StartupState.WAITING):
            file_path = self.stage_files.get(stage_id, "")
            key = (stage_id, "started")
        elif status == StartupState.READY:
            file_path = self.ready_file
            key = (stage_id, "ready")
        elif status == StartupState.FAILED:
            file_path = self.failed_file
            key = (stage_id, "failed")
        else:
            return

        if not file_path or key == self._last_key:
            return
        self._last_key = key
        self._play_once(file_path, key)

    def _play_once(self, file_path, key):
        with self._lock:
            try:
                if self._stop_timer is not None:
                    self._stop_timer.shutdown()
                    self._stop_timer = None
                self.stop_audio("")
                selected = self.select_audio(file_path)
                if not selected.success:
                    rospy.logwarn(
                        "Audio select failed for %s: %s",
                        file_path,
                        selected.message,
                    )
                    return
                played = self.play_audio("")
                if not played.accepted:
                    rospy.logwarn(
                        "Audio play failed for %s: %s", file_path, played.message
                    )
                    return
                self._stop_timer = rospy.Timer(
                    rospy.Duration(self.duration),
                    self._stop_callback,
                    oneshot=True,
                )
                rospy.loginfo("Audio announcement: %s (%s)", key, file_path)
            except (rospy.ServiceException, rospy.ROSException) as exc:
                rospy.logwarn("Audio announcement unavailable: %s", exc)

    def _stop_callback(self, _event):
        with self._lock:
            try:
                self.stop_audio("")
            except rospy.ServiceException as exc:
                rospy.logwarn("Audio stop failed: %s", exc)
            self._stop_timer = None

    def _shutdown(self):
        with self._lock:
            if self._stop_timer is not None:
                self._stop_timer.shutdown()
                self._stop_timer = None
            try:
                self.stop_audio("")
            except (rospy.ServiceException, rospy.ROSException):
                pass


def main():
    rospy.init_node("audio_announce")
    AudioAnnouncer()
    rospy.spin()


if __name__ == "__main__":
    main()
