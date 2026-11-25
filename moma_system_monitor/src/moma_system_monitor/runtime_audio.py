"""State changes for arm work, joystick heartbeat and the upload network."""
import ipaddress
import subprocess
import time
import uuid


def network_connected(interface, required_ssid="JXXT", runner=subprocess.run):
    """Require the exact active Wi-Fi SSID, a connected device and valid IPv4."""
    if not isinstance(required_ssid, str) or not required_ssid:
        return False
    # 读取正在关联的实际 SSID，不使用可以随意命名的连接配置名称。
    wifi = runner(["nmcli", "-t", "-f", "IN-USE,SSID", "device", "wifi", "list",
                   "ifname", interface, "--rescan", "no"],
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2, universal_newlines=True)
    if wifi.returncode:
        return None
    active = [line[2:] for line in wifi.stdout.splitlines() if line.startswith("*:")]
    # SSID 区分大小写；JXXT-guest、jxxt、其他热点都不视为目标网络。
    if active != [required_ssid]:
        return False
    result = runner(["nmcli", "-g", "GENERAL.STATE,IP4.ADDRESS", "device", "show", interface],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2, universal_newlines=True)
    if result.returncode:
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    if lines[0].split()[0] != "100":
        return False
    for value in lines[1:]:
        try:
            address = ipaddress.ip_interface(value).ip
            if not address.is_unspecified and not address.is_loopback and not address.is_link_local:
                return True
        except ValueError:
            continue
    return False


def upload_network_ready(connected, checked_at, interface, required_ssid="JXXT",
                         max_age=6, clock=time.monotonic, probe=None):
    """Fail closed on missing/stale readiness and recheck SSID before each POST."""
    if connected is not True or checked_at is None:
        return False
    age = clock() - checked_at
    if age < 0 or age > max_age:
        return False
    try:
        check = network_connected if probe is None else probe
        return check(interface, required_ssid=required_ssid) is True
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return False


class RuntimeAudio:
    def __init__(self, emit, clock=time.monotonic, joy_startup=5, joy_timeout=2, network_samples=2):
        self.emit, self.clock = emit, clock
        self.joy_monitor_started_at = None
        self.joy_startup, self.joy_timeout = joy_startup, joy_timeout
        self.last_joy = None
        self.joy_state = None
        self.network_samples = max(1, int(network_samples))
        self.network_state = None
        self.network_candidate = None
        self.network_count = 0
        self.cached_announced = False
        self.upload_pending = 0
        self.upload_unfinished = 0
        self.arm_connected = False
        self.arm_connection_at = 0
        self.controller_timer = None
        self.pending_arm = None
        self.navigation_goal_id = None
        self.navigation_goal_stamp = -1
        self.navigation_failed_goals = set()

    def startup(self, stage_id, status):
        if stage_id == "environment":
            self.joy_monitor_started_at = None
            self.joy_state = None
            self.last_joy = None
            return
        stages = ("environment", "sensors", "localization", "base_driver",
                  "navigation_robot", "application", "patrol", "complete")
        base_ready = ((stage_id == "base_driver" and status in (3, 4))
                      or (stage_id in stages and stages.index(stage_id) > stages.index("base_driver")))
        if base_ready and self.joy_monitor_started_at is None:
            self.joy_monitor_started_at = self.clock()
            if self.last_joy is not None and 0 <= self.clock() - self.last_joy <= self.joy_timeout:
                self.joy_state = True
                self.event("joy_connected")

    def navigation_goal(self, goal_id, stamp):
        if not goal_id or stamp < self.navigation_goal_stamp:
            return
        self.navigation_goal_id = goal_id
        self.navigation_goal_stamp = stamp

    def navigation_status(self, statuses):
        """Only announce ABORTED for a goal observed after this monitor started."""
        # A monitor started during navigation can adopt an active goal. Historical
        # terminal entries in GoalStatusArray must never become a new goal.
        active = [(goal_id, stamp) for goal_id, stamp, status in statuses
                  if goal_id and status in (0, 1)]
        if active:
            goal_id, stamp = max(active, key=lambda value: value[1])
            if self.navigation_goal_id is None or stamp > self.navigation_goal_stamp:
                self.navigation_goal(goal_id, stamp)
        for goal_id, _stamp, status in statuses:
            if (status == 4 and goal_id == self.navigation_goal_id
                    and goal_id not in self.navigation_failed_goals):
                self.navigation_failed_goals.add(goal_id)
                self.event("navigation_aborted", "navigation-aborted:" + goal_id, goal_id=goal_id)

    def event(self, kind, event_id=None, **fields):
        payload = dict(fields, event=kind, event_id=event_id or kind + ":" + uuid.uuid4().hex)
        self.emit(payload)

    def joy(self, axes, buttons):
        if not axes or not buttons:
            return
        self.last_joy = self.clock()
        if self.joy_monitor_started_at is None:
            return
        if self.joy_state is not True:
            self.joy_state = True
            self.event("joy_connected")

    def tick(self):
        now = self.clock()
        if self.joy_monitor_started_at is not None:
            if self.joy_state is None:
                failed = now - self.joy_monitor_started_at >= self.joy_startup
            else:
                failed = self.last_joy is None or now - self.last_joy > self.joy_timeout
            if failed and self.joy_state is not False:
                self.joy_state = False
                self.event("joy_failed")
        if self.pending_arm and now - self.pending_arm["requested_at"] > 120:
            self.pending_arm = None

    def arm_connection(self, connected):
        self.arm_connected = bool(connected)
        self.arm_connection_at = self.clock()

    def patrol_event(self, payload):
        kind = payload.get("event")
        operation = payload.get("operation_id")
        if kind == "arm_work_requested" and operation:
            self.pending_arm = dict(payload, requested_at=self.clock(), spoken=False)
        elif (kind == "arm_work_finished" and self.pending_arm
              and operation == self.pending_arm.get("operation_id")):
            self.pending_arm = None

    def arm_feedback(self, feedback):
        timer = feedback.get("controller_timer")
        if not isinstance(timer, (int, float)):
            return
        fresh = self.controller_timer is not None and timer > self.controller_timer
        self.controller_timer = timer
        pending = self.pending_arm
        if (not fresh or not pending or pending["spoken"] or not self.arm_connected
                or self.clock() - self.arm_connection_at > 3):
            return
        # 使用驱动直接提供的运行/点动状态，兼容已有两种控制路径。
        running = (feedback.get("RunningStatus") == 1 or feedback.get("JogStatus") == 1
                   or feedback.get("robot_mode") in (7, 8))
        if running:
            pending["spoken"] = True
            self.event("arm_working", "arm-working:" + pending["operation_id"],
                       task_id=pending.get("task_id"), point_id=pending.get("point_id"))

    def upload_state(self, payload):
        self.upload_pending = max(0, int(payload.get("pending", 0))) + max(0, int(payload.get("uploading", 0)))
        self.upload_unfinished = max(0, int(payload.get("unfinished", 0)))
        self._cached_if_offline()

    def _cached_if_offline(self):
        if self.network_state is False and self.upload_unfinished > 0 and not self.cached_announced:
            self.cached_announced = True
            self.event("network_cached")

    def network(self, connected):
        if connected is None:
            self.network_count = 0
            return False
        if connected == self.network_candidate:
            self.network_count += 1
        else:
            self.network_candidate, self.network_count = connected, 1
        if self.network_count < self.network_samples or connected == self.network_state:
            return False
        previous = self.network_state
        self.network_state = connected
        if connected:
            self.cached_announced = False
            # 有积压时由上传器在真正取出任务上传时发恢复补传事件。
            if previous is None or self.upload_pending == 0:
                self.event("network_connected")
        elif self.upload_unfinished > 0:
            self._cached_if_offline()
        else:
            self.event("network_disconnected")
        return True
