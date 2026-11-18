#!/usr/bin/env python3
"""Curses dashboard for startup and component health state."""

import curses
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
            lines = self.view.render(state, components, diagnostics, (width, height))
            screen.erase()
            for row, line in enumerate(lines):
                try:
                    screen.addnstr(row, 0, line, max(1, width - 1))
                except curses.error:
                    pass
            screen.refresh()
            try:
                if screen.getch() in (ord("q"), ord("Q")):
                    break
            except curses.error:
                pass
            rate.sleep()


def main():
    rospy.init_node("moma_system_console", anonymous=True, disable_signals=True)
    dashboard = Dashboard()
    curses.wrapper(dashboard.run)


if __name__ == "__main__":
    main()
