#!/usr/bin/env python3
"""Command-line bridge from start_all.sh to the monitor services."""

import sys

import rospy

from moma_system_monitor.srv import BeginStage, GetHealth, WaitUntilReady


def usage():
    print("usage: monitor_ctl.py begin <stage_id> | wait <stage_id> [timeout_sec] | get")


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
        response = rospy.ServiceProxy("/moma_system/wait_until_ready", WaitUntilReady)(argv[2], timeout)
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
