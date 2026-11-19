"""Human-readable progress lines for the startup command-line monitor."""

import os
import re
import sys


STARTUP_STATUS_NAMES = {
    0: "IDLE",
    1: "STARTING",
    2: "WAITING",
    3: "READY",
    4: "HEALTHY",
    5: "DEGRADED",
    6: "FAILED",
}

COMPONENT_STATUS_NAMES = {
    0: "NOT_STARTED",
    1: "STARTING",
    2: "READY",
    3: "HEALTHY",
    4: "DEGRADED",
    5: "STALE",
    6: "FAILED",
}


ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "cyan": "\033[36m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "red": "\033[31m",
    "dim": "\033[2m",
}
ANSI_SEQUENCE = re.compile(r"\033\[[0-?]*[ -/]*[@-~]")


def terminal_colors_enabled(stream=None, environment=None):
    """Return whether ANSI colors are appropriate for the output stream."""

    stream = sys.stdout if stream is None else stream
    environment = os.environ if environment is None else environment
    is_tty = getattr(stream, "isatty", lambda: False)()
    return bool(is_tty) and "NO_COLOR" not in environment


def screen_refresh(use_color):
    """Return the ANSI refresh sequence only when terminal control is enabled."""

    return "\033[2J\033[H" if use_color else ""


def _status_name(status, names):
    return names.get(status, str(status))


def _color(text, color, enabled):
    if not enabled:
        return text
    return "{}{}{}".format(ANSI[color], text, ANSI["reset"])


def _single_line(text, width):
    """Strip controls and fit text into one bounded terminal line."""

    text = ANSI_SEQUENCE.sub("", str(text))
    text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    width = max(0, int(width))
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def _status_color(status_name):
    if status_name in ("HEALTHY", "READY"):
        return "green"
    if status_name in ("FAILED", "STALE"):
        return "red"
    if status_name in ("STARTING", "WAITING", "DEGRADED"):
        return "yellow"
    return "cyan"


def _progress_bar(progress, width=30, use_color=False):
    progress = max(0.0, min(1.0, float(progress)))
    filled = int(round(progress * width))
    filled_text = "█" * filled
    empty_text = "░" * (width - filled)
    if use_color:
        filled_text = _color(filled_text, "green", True)
        empty_text = _color(empty_text, "dim", True)
    return "[{}{}]".format(filled_text, empty_text)


def format_startup_screen(health, logs=(), max_logs=10, use_color=False):
    """Return a bounded-height startup dashboard for terminal refreshes."""

    state = health.startup_state
    stage_status = _status_name(state.status, STARTUP_STATUS_NAMES)
    stage_name = state.stage_name or state.stage_id or "unknown"
    colored_status = _color(
        stage_status, _status_color(stage_status), use_color
    )
    max_logs = max(0, int(max_logs))
    recent_logs = [
        _single_line(log, 78) for log in list(logs)[-max_logs:]
    ]
    waiting_for = _single_line(state.waiting_for or "none", 70)
    lines = [
        _color("moma-patrol-system", "bold", use_color),
        "=" * 80,
        "STAGE: {}/{} {} ({})".format(
            state.stage_index,
            state.stage_total,
            stage_name,
            state.stage_id or "unknown",
        ),
        "STATUS: {}".format(colored_status),
        "PROGRESS: {} {:5.1f}%".format(
            _progress_bar(state.progress, use_color=use_color),
            state.progress * 100.0,
        ),
        "WAITING: {}".format(
            _color(waiting_for, "yellow", use_color)
        ),
        "LOGS (latest {}):".format(max_logs),
        "-" * 80,
    ]
    lines.extend(recent_logs or ["waiting for monitor data..."])
    return lines


def _active_component_names(waiting_for):
    names = set()
    for check in (waiting_for or "").split(","):
        component_name = check.strip().split(":", 1)[0]
        if component_name:
            names.add(component_name)
    return names


def format_health_progress(health, use_color=False):
    """Return concise, stage-focused log lines for a GetHealth response."""

    state = health.startup_state
    stage_status = _status_name(state.status, STARTUP_STATUS_NAMES)
    stage_name = state.stage_name or state.stage_id or "unknown"
    colored_status = _color(stage_status, _status_color(stage_status), use_color)
    lines = [
        "[startup] stage {}/{} {} ({}) status={} progress={:.1f}%".format(
            state.stage_index,
            state.stage_total,
            stage_name,
            state.stage_id,
            colored_status,
            state.progress * 100.0,
        )
    ]
    if state.waiting_for:
        lines.append(
            "[startup] waiting_for: {}".format(
                _color(state.waiting_for, "yellow", use_color)
            )
        )

    active_names = _active_component_names(state.waiting_for)
    for component in sorted(health.components, key=lambda item: item.name):
        if active_names and component.name not in active_names:
            continue
        status = _status_name(component.status, COMPONENT_STATUS_NAMES)
        colored_status = _color(status, _status_color(status), use_color)
        detail = component.detail or "no detail"
        lines.append(
            "[health] {} {}: {}".format(component.name, colored_status, detail)
        )
        if component.message_age > 0.0 or component.observed_rate > 0.0:
            lines.append(
                "[health] {} metrics: age={:.2f}s rate={:.2f}Hz".format(
                    component.name,
                    component.message_age,
                    component.observed_rate,
                )
            )
        for item in getattr(component, "metadata", [])[:3]:
            lines.append("[health] {} config: {}".format(component.name, item))
    if state.error:
        lines.append(
            "[startup] error: {}".format(_color(state.error, "red", use_color))
        )
    return lines
