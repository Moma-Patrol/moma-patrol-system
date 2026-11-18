#!/usr/bin/env python3
"""Command-line bridge from start_all.sh to the monitor services."""

import sys
import threading
import time
from collections import deque

import rospy

from moma_system_monitor.srv import BeginStage, GetHealth, WaitUntilReady
from moma_system_monitor.progress import (
    format_health_progress,
    format_startup_screen,
    screen_refresh,
    terminal_colors_enabled,
)


def usage():
    print("usage: monitor_ctl.py begin <stage_id> | wait <stage_id> [timeout_sec] | get")


def wait_with_progress(wait_service, get_health_service, stage_id, timeout):
    """Wait for readiness while refreshing one bounded startup dashboard."""

    result = {}

    def wait_for_service():
        try:
            result["response"] = wait_service(stage_id, timeout)
        except Exception as exc:  # propagate service errors to the main thread
            result["error"] = exc

    worker = threading.Thread(target=wait_for_service, name="wait-until-ready")
    worker.daemon = True
    worker.start()

    last_signature = None
    last_print = 0.0
    recent_logs = deque(maxlen=10)
    last_health = None
    use_color = terminal_colors_enabled(sys.stdout)

    def render(health):
        sys.stdout.write(screen_refresh(use_color))
        sys.stdout.write(
            "\n".join(
                format_startup_screen(health, recent_logs, use_color=use_color)
            )
        )
        sys.stdout.write("\n")
        sys.stdout.flush()

    while worker.is_alive() and not rospy.is_shutdown():
        try:
            health = get_health_service()
            last_health = health
            lines = format_health_progress(health, use_color=use_color)
            signature = tuple(lines)
            now = time.monotonic()
            if signature != last_signature or now - last_print >= 10.0:
                recent_logs.extend(lines[1:])
                render(health)
                last_signature = signature
                last_print = now
        except Exception as exc:
            recent_logs.append("[health] query failed: {}".format(exc))
            if last_health is not None:
                render(last_health)
        worker.join(timeout=2.0)

    worker.join()
    if "error" in result:
        raise result["error"]
    try:
        health = get_health_service()
        recent_logs.append("[startup] {}".format(result["response"].message))
        render(health)
    except Exception:
        pass
    return result["response"]


def main(argv):
    if len(argv) < 2 or argv[1] not in ("begin", "wait", "get"):
        usage()
        return 2

    rospy.init_node("moma_system_monitor_ctl", anonymous=True, disable_signals=True)
    command = argv[1]
    if command == "begin":
        if len(argv) != 3:
            usage()
            return 2
        rospy.wait_for_service("/moma_system/begin_stage")
        response = rospy.ServiceProxy("/moma_system/begin_stage", BeginStage)(argv[2])
        print(response.message)
        return 0 if response.accepted else 1

    if command == "wait":
        if len(argv) not in (3, 4):
            usage()
            return 2
        timeout = float(argv[3]) if len(argv) == 4 else 0.0
        rospy.wait_for_service("/moma_system/wait_until_ready")
        wait_service = rospy.ServiceProxy("/moma_system/wait_until_ready", WaitUntilReady)
        rospy.wait_for_service("/moma_system/get_health")
        get_health_service = rospy.ServiceProxy("/moma_system/get_health", GetHealth)
        print(
            "[startup] waiting for stage {} (timeout {}s)".format(argv[2], timeout or "configured"),
            flush=True,
        )
        response = wait_with_progress(wait_service, get_health_service, argv[2], timeout)
        print(response.message)
        for check in response.failed_checks:
            print("FAILED: {}".format(check), file=sys.stderr)
        return 0 if response.ready else 1

    rospy.wait_for_service("/moma_system/get_health")
    response = rospy.ServiceProxy("/moma_system/get_health", GetHealth)()
    print(response.startup_state)
    for component in response.components:
        print(component)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
