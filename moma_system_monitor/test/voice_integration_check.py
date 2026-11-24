#!/usr/bin/env python3
"""Isolated ROS + localhost upload integration; fake audio, no hardware drivers."""
import json
import importlib.util
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def wait_for(predicate, message, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise RuntimeError(message)


def main():
    root = Path(__file__).resolve().parents[2]
    port = 11313
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError("Test port 11313 is occupied")
    temp = tempfile.TemporaryDirectory(prefix="moma-voice-integration-")
    scratch = Path(temp.name)
    environment = os.environ.copy()
    environment.update(ROS_MASTER_URI="http://127.0.0.1:11313", ROS_IP="127.0.0.1",
                       ROS_LOG_DIR=str(scratch / "ros-logs"), MOMA_UPLOAD_DIR=str(scratch / "uploads"),
                       PYTHONDONTWRITEBYTECODE="1", NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    environment.pop("ROS_HOSTNAME", None)
    environment.pop("ROS_NAMESPACE", None)
    # Candidate trees have no package __init__; installed source trees must keep
    # the catkin relay package first so generated .msg modules remain visible.
    if not (root / "moma_system_monitor/src/moma_system_monitor/__init__.py").exists():
        environment["PYTHONPATH"] = str(root / "moma_system_monitor/src") + os.pathsep + environment.get("PYTHONPATH", "")
    os.environ.update({key: environment[key] for key in ("ROS_MASTER_URI", "ROS_IP", "MOMA_UPLOAD_DIR", "NO_PROXY", "no_proxy")})
    os.environ.pop("ROS_HOSTNAME", None)
    os.environ.pop("ROS_NAMESPACE", None)
    calls = []
    completion_payloads = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == '/completed':
                completion_payloads.append(json.loads(body))
                calls.append('completed')
                code = '1' if len(completion_payloads) == 1 else '0'
            else:
                calls.append("A" if b'"pointId": "A"' in body else "B")
                code = '1' if len(calls) == 1 else '0'
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"code": code}).encode())

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    environment["REPORT_DATA_URL"] = "http://127.0.0.1:{}/reportData".format(server.server_port)
    environment["REPORT_COMPLETE_URL"] = "http://127.0.0.1:{}/completed".format(server.server_port)
    processes = []
    success = False

    def start(name, command):
        log = (scratch / (name + ".log")).open("wb")
        process = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((name, process, log))
        return process

    def played():
        path = scratch / "played.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    try:
        start("master", ["roscore", "-p", str(port)])
        import xmlrpc.client

        def master_ready():
            try:
                return xmlrpc.client.ServerProxy(environment["ROS_MASTER_URI"]).getPid("/test")[0] == 1
            except OSError:
                return False
        wait_for(master_ready, "Isolated ROS master did not start")
        fake = scratch / "fake_audio.py"
        fake.write_text('''import json, pathlib, rospy
from robot_audio_player.srv import PlayOnce, PlayOnceResponse, GetAudioStatus, GetAudioStatusResponse
rospy.init_node('fake_voice_test_player')
tasks = {}
def play(req):
    task_id = str(len(tasks) + 1)
    tasks[task_id] = req.file_path
    with pathlib.Path(''' + repr(str(scratch / "played.jsonl")) + ''').open('a') as f:
        f.write(json.dumps(req.file_path) + '\\n')
    return PlayOnceResponse(accepted=True, task_id=task_id, message='fake audio accepted')
def status(req):
    key = req.task_id or (list(tasks)[-1] if tasks else '')
    return GetAudioStatusResponse(found=key in tasks, task_id=key, state='FINISHED' if key in tasks else 'IDLE',
                                  file_path=tasks.get(key,''), message='isolated fake audio')
rospy.Service('/audio/play_once', PlayOnce, play)
rospy.Service('/audio/status', GetAudioStatus, status)
rospy.spin()
''')
        start("fake-audio", [sys.executable, "-B", str(fake)])
        import rospy
        rospy.init_node("voice_integration_driver", anonymous=True, disable_signals=True)
        rospy.wait_for_service("/audio/status", timeout=15)
        start("announcer", [sys.executable, "-B", str(root / "moma_system_monitor/scripts/audio_announce.py"),
                             "_config:=" + str(root / "moma_system_monitor/config/audio_announce.yaml")])
        # Load this tree's pure logic explicitly; catkin's generated .msg relay
        # package may otherwise bind a temporary candidate to production sources.
        runtime_script = scratch / 'isolated_runtime.py'
        runtime_script.write_text(
            "import importlib.util,sys,runpy\n"
            + "spec=importlib.util.spec_from_file_location('moma_system_monitor.runtime_audio',"
            + repr(str(root / 'moma_system_monitor/src/moma_system_monitor/runtime_audio.py')) + ")\n"
            + "module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)\n"
            + "runpy.run_path(" + repr(str(root / 'moma_system_monitor/scripts/runtime_audio_node.py')) + ",run_name='__main__')\n")
        start("runtime", [sys.executable, "-B", str(runtime_script),
                           "_config:=" + str(root / "moma_system_monitor/config/runtime_audio.yaml"), "_monitor_network:=false"])
        bridge = root / "ros_http_bridge/ros_http_bridge/http_bridge_node.py"
        bridge_python = os.environ.get("MOMA_BRIDGE_PYTHON", sys.executable)
        if not importlib.util.find_spec("flask") and "MOMA_BRIDGE_PYTHON" not in os.environ:
            detection_python = Path.home() / "miniconda3/envs/detection/bin/python"
            if detection_python.is_file():
                bridge_python = str(detection_python)
        ssid_file = scratch / "allow-JXXT"
        ssid_file.write_text("another-network")
        uploader_script = scratch / "isolated_uploader.py"
        uploader_script.write_text(
            "import sys,runpy,functools,pathlib,importlib.util\n"
            + "sys.path.insert(0," + repr(str(bridge.parent)) + ")\n"
            + "spec=importlib.util.spec_from_file_location('moma_system_monitor.runtime_audio'," + repr(str(root / "moma_system_monitor/src/moma_system_monitor/runtime_audio.py")) + ")\n"
            + "module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)\n"
            + "m=runpy.run_path(" + repr(str(bridge)) + ")\n"
            + "ssid_file=pathlib.Path(" + repr(str(ssid_file)) + ")\n"
            + "def probe(interface,required_ssid): return ssid_file.exists() and ssid_file.read_text()==required_ssid\n"
            + "g=m['httpNode']._upload_network_ready.__globals__\n"
            + "g['upload_network_ready']=functools.partial(g['upload_network_ready'],probe=probe)\n"
            + "m['run_ros_worker']('isolated_test')\n")
        uploader = start("uploader", [bridge_python, "-B", str(uploader_script)])
        from sensor_msgs.msg import Joy
        from std_msgs.msg import Bool, String
        from dobot_v4_bringup.msg import RobotStatus
        from actionlib_msgs.msg import GoalID, GoalStatus, GoalStatusArray
        from move_base_msgs.msg import MoveBaseActionGoal
        joy = rospy.Publisher("/joy_teleop/joy", Joy, queue_size=10)
        feed = rospy.Publisher("/dobot_v4_bringup/msg/FeedInfo", String, queue_size=10)
        robot = rospy.Publisher("/dobot_v4_bringup/msg/RobotStatus", RobotStatus, queue_size=1, latch=True)
        event = rospy.Publisher("/moma_system/patrol_audio_event", String, queue_size=10)
        net = rospy.Publisher("/moma_system/network_state", Bool, queue_size=1, latch=True)
        goals = rospy.Publisher('/move_base/goal', MoveBaseActionGoal, queue_size=10)
        statuses = rospy.Publisher('/move_base/status', GoalStatusArray, queue_size=10)
        wait_for(lambda: joy.get_num_connections() and feed.get_num_connections() and net.get_num_connections(), "Runtime/uploader subscriptions missing")
        wait_for(lambda: "joy_failed.mp3" in played(), "Joystick initial-timeout voice did not reach announcer", seconds=12)
        for _ in range(5):
            joy.publish(Joy(axes=[0.0], buttons=[0]))
            time.sleep(0.1)
        wait_for(lambda: "joy_connected.mp3" in played(), "Joystick connection voice missing")
        wait_for(lambda: played().count("joy_failed.mp3") >= 2, "Joystick disconnect voice missing", seconds=8)
        print("PASS: joystick timeout -> connect -> heartbeat loss, through real ROS callbacks")
        robot.publish(RobotStatus(is_connected=True, is_enable=True))
        feed.publish(String(data=json.dumps({"controller_timer": 1, "RunningStatus": 0, "robot_mode": 5})))
        time.sleep(0.3)
        event.publish(String(data=json.dumps({"event": "arm_work_requested", "event_id": "request-A", "operation_id": "A"})))
        time.sleep(0.3)
        for timer in range(2, 6):
            feed.publish(String(data=json.dumps({"controller_timer": timer, "RunningStatus": 1, "robot_mode": 7})))
            time.sleep(0.1)
        wait_for(lambda: "arm_working.mp3" in played(), "Arm work voice missing")
        assert played().count("arm_working.mp3") == 1, played()
        print("PASS: requested arm action + new running feedback -> one announcement")
        wait_for(lambda: goals.get_num_connections() and statuses.get_num_connections(), 'Navigation subscriptions missing')
        old = GoalID(id='historical', stamp=rospy.Time(1))
        statuses.publish(GoalStatusArray(status_list=[GoalStatus(goal_id=old, status=4)]))
        time.sleep(0.5)
        assert played().count('navigation_aborted.mp3') == 0
        for index, key in enumerate(('navigation-A', 'navigation-B'), 1):
            goal = GoalID(id=key, stamp=rospy.Time(10 + index))
            goals.publish(MoveBaseActionGoal(goal_id=goal))
            time.sleep(0.3)
            for _ in range(5):
                statuses.publish(GoalStatusArray(status_list=[GoalStatus(goal_id=old, status=4),
                                                              GoalStatus(goal_id=goal, status=4)]))
                time.sleep(0.1)
            wait_for(lambda: played().count('navigation_aborted.mp3') == index, 'Navigation ABORTED voice missing')
        time.sleep(0.5)
        assert played().count('navigation_aborted.mp3') == 2
        print('PASS: monitor ignores historical ABORTED; repeated status 4 speaks once per new goal')
        sys.path.insert(0, str(bridge.parent))
        from upload_queue import UploadQueue
        store = UploadQueue()
        image = scratch / "test.jpg"
        image.write_bytes(b"isolated-image")
        net.publish(Bool(data=False))
        time.sleep(1)
        for point in ("A", "B"):
            store.enqueue(image, {"id": 1, "pointId": point}, "integration-task")
        payload = {'id': 1, 'timestamp': '2026-11-24 12:00:00', 'patrolResult': {
            'totalSummary': {'totalCount': 2, 'inspectedCount': 2, 'abnormalCount': 0},
            'subcategoryList': {key: {'targetInspectionCount': 0, 'inspectedCount': 0, 'abnormalCount': 0}
                                for key in ('countVerify', 'installationPosition', 'physicalMeasurement')}}}
        store.close_task("integration-task", 1, 2, completion=payload)
        # Compatibility service accepts a durable registration, never posts immediately.
        from moma_service.msg import ResultCount
        from moma_service.srv import RobotCompleted, RobotCompletedRequest
        rospy.wait_for_service('/robot/complete', timeout=15)
        request = RobotCompletedRequest(task_id=1, total_summary=ResultCount(total_count=2, inspected_count=2, abnormal_count=0))
        registered = rospy.ServiceProxy('/robot/complete', RobotCompleted)(request)
        assert registered.code == '0' and 'waiting_images' in registered.message, registered
        time.sleep(1)
        assert calls == [], "Uploader ignored disconnected state"
        assert "upload_completed.mp3" not in played()
        net.publish(Bool(data=True))
        time.sleep(1)
        assert calls == [], "Unverified SSID bypassed the uploader guard"
        assert store.status()["pending"] == 2
        print("PASS: wrong SSID blocks uploads even with a true cached network flag")
        (scratch / "allow-JXXT").write_text("JXXT")
        net.publish(Bool(data=True))
        wait_for(lambda: store.status()["unfinished"] == 0, "Upload queue did not drain", seconds=15)
        wait_for(lambda: "upload_completed.mp3" in played(), "Upload-completed voice missing")
        wait_for(lambda: not store.events(), "Announcer did not acknowledge durable events")
        wait_for(lambda: len(completion_payloads) == 1, 'Completed POST missing after last photo success')
        # Stop and restart the actual ROS uploader child while completion is pending.
        os.killpg(uploader.pid, signal.SIGINT)
        uploader.wait(timeout=8)
        assert store.status()['completion_reports'][0]['state'] == 'pending'
        assert calls == ["A", "B", "A", 'completed'], calls
        start('uploader-restarted', [bridge_python, '-B', str(uploader_script)])
        net.publish(Bool(data=True))
        wait_for(lambda: store.status()['completion_reports'][0]['state'] == 'done',
                 'Durable completion did not recover after uploader restart', seconds=20)
        assert calls == ['A', 'B', 'A', 'completed', 'completed'], calls
        assert completion_payloads == [payload, payload], completion_payloads
        assert image.read_bytes() == b"isolated-image", "Original image was changed"
        assert not list((store.directory / "images").iterdir()), "Successful private caches were not deleted"
        assert store.status()["done"] == 2, "Successful dedup records were not retained"
        assert store.status()["cleanup_pending"] == 0
        assert played().count("upload_completed.mp3") == 1
        assert played().count("network_upload_resumed.mp3") == 1
        print("PASS: offline pause -> A failed -> B succeeded -> A retried -> upload voice ACK")
        print('PASS: completed waits for all images; failed completed survives real worker restart and succeeds')
        print('PASS: ROS /robot/complete returns durable registration status; frozen HTTP payload reused')
        print("PASS: successful private caches deleted; original image and 2 done records retained")
        print("PASS: isolated integration complete; fake audio only, localhost backend only")
        success = True
        return 0
    finally:
        for _name, process, log in reversed(processes):
            if process.poll() is None:
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(process.pid, sig)
                    except ProcessLookupError:
                        break
                    try:
                        process.wait(timeout=3)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            log.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        if not success:
            for name, _process, _log in processes:
                print(name + ":\n" + (scratch / (name + ".log")).read_text(errors="replace")[-3500:], file=sys.stderr)
        temp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
