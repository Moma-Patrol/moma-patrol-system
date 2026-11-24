#!/usr/bin/env python3
"""Audible tests on a dedicated, loopback ROS master; run on the robot via SSH.

source /home/shansu/moma_github_ws/devel/setup.bash
python3 /home/shansu/moma_github_ws/src/moma-patrol-system/moma_system_monitor/test/listen_voice.py --all
"""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

import yaml

DEFAULT_ROOT = "/home/shansu/moma_github_ws/src/moma-patrol-system"
FAULTS = {
    "realsense_failed": ("realsense", "topic:/camera/color/image_raw:stale"),
    "livox_failed": ("livox", "topic:/livox/lidar:stale"),
    "mvs_failed": ("mvs", "node:/camera_stream_node:missing"),
    "localization_tf_failed": ("localization_tf", "tf:map->body:stale"),
    "base_driver_failed": ("base_driver", "topic:/odom:stale"),
    "robot_alarm": ("robot", "robot:alarm:42"),
    "arm_emergency_stop": ("robot", "robot:alarm:1537"),
    "detect_service_failed": ("detector", "http:detect_health:unreachable"),
}
SPECIAL = {
    "base_emergency_stop", "battery_low", "localization_wait_initial_pose",
    "localization_ready", "localization_failed", "base_driver_init_ready",
    "base_driver_init_failed", "patrol_received", "patrol_arrived",
    "patrol_completed", "navigation_aborted",
}
DIRECT_EVENTS = {
    "arm_working", "joy_connected", "joy_failed", "network_connected",
    "network_disconnected", "network_cached", "network_upload_resumed", "upload_completed",
}
SPECIAL |= DIRECT_EVENTS


def wait_until(predicate, timeout, message):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise RuntimeError(message)


class IsolatedTest:
    def __init__(self, root, port, config):
        self.root, self.port, self.config = root, port, config
        self.processes = []
        self.temp = tempfile.TemporaryDirectory(prefix="moma-voice-test-")
        self.temp_path = Path(self.temp.name)
        self.env = os.environ.copy()
        self.env.update(ROS_MASTER_URI="http://127.0.0.1:{}".format(port),
                        ROS_IP="127.0.0.1", ROS_LOG_DIR=str(self.temp_path / "ros-log"),
                        PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("ROS_HOSTNAME", None)
        self.env.pop("ROS_NAMESPACE", None)

    def start(self, name, command):
        log = (self.temp_path / (name + ".log")).open("wb")
        process = subprocess.Popen(command, env=self.env, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        self.processes.append((name, process, log))
        return process

    def check_children(self):
        for name, process, _log in self.processes:
            if process.poll() is not None:
                raise RuntimeError("{} exited unexpectedly ({})".format(name, process.returncode))

    def setup(self, events=True):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                raise RuntimeError("Port {} is occupied; choose another with --port.".format(self.port))
        os.environ.update(ROS_MASTER_URI=self.env["ROS_MASTER_URI"], ROS_IP="127.0.0.1")
        os.environ.pop("ROS_HOSTNAME", None)
        os.environ.pop("ROS_NAMESPACE", None)
        import xmlrpc.client
        self.start("master", ["roscore", "-p", str(self.port)])

        def master_ready():
            self.check_children()
            try:
                return xmlrpc.client.ServerProxy(self.env["ROS_MASTER_URI"]).getPid("/voice_test")[0] == 1
            except OSError:
                return False
        wait_until(master_ready, 15, "Isolated ROS master did not start")
        import rospy
        self.rospy = rospy
        rospy.init_node("voice_test_driver", anonymous=True, disable_signals=True)
        audio_config = yaml.safe_load((self.root / "moma_system_monitor/config/audio.yaml").read_text())
        audio_config["loop_enabled"] = False
        audio_path = self.temp_path / "audio.yaml"
        audio_path.write_text(yaml.safe_dump(audio_config, allow_unicode=True))
        self.start("player", ["roslaunch", "robot_audio_player", "audio.launch",
                              "config_file:=" + str(audio_path)])
        from robot_audio_player.srv import GetAudioStatus, PlayOnce
        rospy.wait_for_service("/audio/status", timeout=20)
        rospy.wait_for_service("/audio/play_once", timeout=20)
        self.status = rospy.ServiceProxy("/audio/status", GetAudioStatus)
        self.play = rospy.ServiceProxy("/audio/play_once", PlayOnce)
        if not events:
            return
        # Test only event announcements, so fixture startup states stay silent.
        test_config = dict(self.config, stage_files={}, ready_file="", failed_file="")
        announce_path = self.temp_path / "announce.yaml"
        announce_path.write_text(yaml.safe_dump(test_config, allow_unicode=True))
        self.start("announcer", [sys.executable, "-B", str(self.root / "moma_system_monitor/scripts/audio_announce.py"),
                                 "_config:=" + str(announce_path)])
        from moma_system_monitor.msg import ComponentHealth, StartupState
        from nav_msgs.msg import Odometry
        from std_msgs.msg import Int32, String
        self.ComponentHealth, self.StartupState = ComponentHealth, StartupState
        self.Odometry, self.Int32, self.String = Odometry, Int32, String
        topics = {
            "stage": ("/moma_system/startup_state", StartupState),
            "health": ("/moma_system/component_health", ComponentHealth),
            "odom": ("/map_to_odom", Odometry),
            "battery": ("/battery", Int32),
            "travel": ("/travel/error_code", String),
            "patrol": ("/moma_system/patrol_audio_event", String),
        }
        self.pubs = {key: rospy.Publisher(topic, msg_type, queue_size=10)
                     for key, (topic, msg_type) in topics.items()}

        def connected():
            self.check_children()
            return all(pub.get_num_connections() for pub in self.pubs.values())
        wait_until(connected, 15, "Announcer subscriptions did not connect")

    def stage(self, stage_id, status, waiting_for=""):
        msg = self.StartupState(stage_id=stage_id, status=status, waiting_for=waiting_for,
                                stage_started_at=self.rospy.Time.now())
        self.pubs["stage"].publish(msg)
        time.sleep(0.2)

    def health(self, name, checks):
        self.pubs["health"].publish(self.ComponentHealth(name=name, failed_checks=checks))

    def reset(self):
        self.stage("environment", 2)
        self.pubs["battery"].publish(self.Int32(data=100))
        self.pubs["travel"].publish(self.String(data="Error_code1: 0x0, Error_code2: 0x0"))
        self.health("robot", [])
        time.sleep(0.2)
        self.stage("complete", 3)

    def trigger(self, event):
        if event in FAULTS:
            name, check = FAULTS[event]
            self.health(name, [check])
        elif event == "base_emergency_stop":
            self.pubs["travel"].publish(self.String(data="Error_code1: 0x5442, Error_code2: 0x5442"))
        elif event == "battery_low":
            print("  Publishing 4% battery for 11 seconds...", flush=True)
            deadline = time.monotonic() + 11
            while time.monotonic() < deadline:
                self.pubs["battery"].publish(self.Int32(data=4))
                time.sleep(0.2)
        elif event == "localization_wait_initial_pose":
            self.stage("localization", 2, "initial_pose:topic:/initialpose:no_data")
        elif event == "localization_ready":
            self.stage("localization", 2)
            self.pubs["odom"].publish(self.Odometry())
        elif event == "localization_failed":
            self.stage("localization", 6)
        elif event == "base_driver_init_ready":
            self.stage("base_driver", 3)
        elif event == "base_driver_init_failed":
            self.stage("base_driver", 6)
        elif event in {"patrol_received", "patrol_arrived", "patrol_completed", "navigation_aborted"} | DIRECT_EVENTS:
            self.pubs["patrol"].publish(self.String(data=json.dumps({
                "event": event, "event_id": "voice-test-{}-{}".format(event, time.monotonic_ns()),
                "task_id": "VOICE_TEST", "robot_id": 0, "point_id": "TEST",
            })))
        else:
            raise RuntimeError("No trigger implemented: " + event)

    def wait_playback(self, file_name, previous_id=None, task_id=None):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            self.check_children()
            result = self.status(task_id or "")
            if result.found and Path(result.file_path).name == file_name and result.task_id != previous_id:
                task_id = result.task_id
                if result.state == "FINISHED":
                    print("  PASS: {} (FINISHED)".format(file_name), flush=True)
                    return
                if result.state in ("FAILED", "STOPPED"):
                    raise RuntimeError("{}: {} {}".format(file_name, result.state, result.message))
            time.sleep(0.1)
        raise RuntimeError("Timed out waiting for " + file_name)

    def test_event(self, event):
        self.reset()
        previous_id = self.status("").task_id
        print("TEST: " + event, flush=True)
        self.trigger(event)
        self.wait_playback(self.config["event_files"][event], previous_id=previous_id)

    def test_file(self, file_name):
        print("LISTEN: " + file_name, flush=True)
        result = self.play(file_name)
        if not result.accepted:
            raise RuntimeError(result.message)
        self.wait_playback(file_name, task_id=result.task_id)

    def close(self, show_logs=False):
        for _name, process, log in reversed(self.processes):
            if process.poll() is None:
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(process.pid, sig)
                    except ProcessLookupError:
                        break
                    try:
                        process.wait(timeout=4)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            log.close()
        if show_logs:
            for name, _process, _log in self.processes:
                text = (self.temp_path / (name + ".log")).read_text(errors="replace")
                print("\n{} log:\n{}".format(name, text[-2500:]), file=sys.stderr)
        self.temp.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(DEFAULT_ROOT))
    parser.add_argument("--port", type=int, default=11312)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--all", action="store_true", help="Test all configured announcer inputs (default); runtime sources have separate integration tests")
    modes.add_argument("--event", help="Test one event trigger")
    modes.add_argument("--files", action="store_true", help="Listen to all configured MP3 files, including startup")
    modes.add_argument("--list", action="store_true", help="List events without starting ROS or playing audio")
    modes.add_argument("--check", action="store_true", help="Check isolated ROS nodes and connections without playing audio")
    args = parser.parse_args()
    config = yaml.safe_load((args.root / "moma_system_monitor/config/audio_announce.yaml").read_text())
    events = list(config["event_files"])
    if args.list:
        for event in events:
            print("{} -> {}".format(event, config["event_files"][event]))
        return 0
    if args.event and args.event not in events:
        parser.error("Unknown event; use --list")
    if not set(events).issubset(set(FAULTS) | SPECIAL):
        parser.error("Some configured events need a new trigger in this test script")
    test = IsolatedTest(args.root, args.port, config)
    success = False
    try:
        test.setup(events=not args.files)
        if args.check:
            print("Isolated ROS master, player services and all 6 announcer input topics connected. No test audio requested.")
        elif args.files:
            files = list(dict.fromkeys(list(config["stage_files"].values()) +
                                      [config["ready_file"], config["failed_file"]] +
                                      list(config["event_files"].values())))
            for name in files:
                test.test_file(name)
            print("All {} audio files completed. Confirm the spoken content by listening.".format(len(files)))
        else:
            selected = [args.event] if args.event else events
            for event in selected:
                test.test_event(event)
            print("All {} event triggers passed. Confirm the spoken content by listening.".format(len(selected)))
        success = True
        return 0
    except KeyboardInterrupt:
        print("Interrupted; cleaning up test processes.", file=sys.stderr)
        return 130
    except Exception as exc:
        print("FAILED: " + str(exc), file=sys.stderr)
        return 1
    finally:
        test.close(show_logs=not success)


if __name__ == "__main__":
    sys.exit(main())
