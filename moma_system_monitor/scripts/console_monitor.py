#!/usr/bin/env python3
"""Curses dashboard for startup and component health state."""

import curses
import os
import subprocess
import threading

import rospy

from moma_system_monitor.msg import ComponentHealth, StartupState
from diagnostic_msgs.msg import DiagnosticArray
from moma_system_monitor.console_view import ConsoleView


class Dashboard:
    def __init__(self):
        self.view = ConsoleView()
        self.lock = threading.Lock()
        self.startup_state = None
        self.components = {}
        self.diagnostics = []
        self.session = os.environ.get("SESSION") or "robot"
        self.confirm_stop = False
        self.stop_process = None
        self.stop_message = ""

        rospy.Subscriber("/moma_system/startup_state", StartupState, self._startup_callback, queue_size=1)
        rospy.Subscriber("/moma_system/component_health", ComponentHealth, self._component_callback, queue_size=20)
        rospy.Subscriber("/moma_system/diagnostics", DiagnosticArray, self._diagnostic_callback, queue_size=10)

    def _startup_callback(self, message):
        with self.lock:
            self.startup_state = message

    def _component_callback(self, message):
        with self.lock:
            self.components[message.name] = message

    def _diagnostic_callback(self, message):
        with self.lock:
            self.diagnostics = [status.message for status in message.status if status.message]

    def footer(self):
        if self.stop_process is not None:
            if self.stop_process.poll() is None:
                return "正在停止 {}".format(self.session)
            output, _ = self.stop_process.communicate()
            if self.stop_process.returncode:
                self.stop_message = "停止失败 " + (output.strip().splitlines() or ["请查看系统日志"])[-1]
            else:
                self.stop_message = "停止检查完成"
            self.stop_process = None
        if self.confirm_stop:
            return "停止 {} 机器人系统？ Y 确认 / N 取消".format(self.session)
        return "S 停止系统 | Q 退出界面  " + self.stop_message

    def handle_key(self, key):
        if self.confirm_stop:
            if key in (ord("y"), ord("Y")):
                self.confirm_stop = False
                try:
                    self.stop_process = subprocess.Popen(
                        ["rosrun", "moma_system_monitor", "stop_system.sh"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True,
                    )
                except OSError as exc:
                    self.stop_message = "无法启动停止脚本 " + str(exc)
            elif key in (ord("n"), ord("N"), 27):
                self.confirm_stop = False
            return True
        if key in (ord("s"), ord("S")) and self.stop_process is None:
            self.confirm_stop = True
        return key not in (ord("q"), ord("Q"))

    def run(self, screen):
        screen.nodelay(True)
        screen.keypad(True)
        rate = rospy.Rate(5.0)
        while not rospy.is_shutdown():
            with self.lock:
                state = self.startup_state
                components = list(self.components.values())
                diagnostics = list(self.diagnostics)
            height, width = screen.getmaxyx()
            lines = self.view.render(state, components, diagnostics, (width, max(0, height - 1)))
            screen.erase()
            for row, line in enumerate(lines):
                try:
                    screen.addnstr(row, 0, line, max(1, width - 1))
                except curses.error:
                    pass
            try:
                screen.addnstr(height - 1, 0, self.footer(), max(1, width - 1))
            except curses.error:
                pass
            screen.refresh()
            if not self.handle_key(screen.getch()):
                break
            rate.sleep()


def main():
    rospy.init_node("moma_system_console", anonymous=True, disable_signals=True)
    dashboard = Dashboard()
    curses.wrapper(dashboard.run)


if __name__ == "__main__":
    main()
