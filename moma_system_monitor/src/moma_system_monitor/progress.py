"""Human-readable progress lines for the startup command-line monitor."""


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


def _status_name(status, names):
    return names.get(status, str(status))


def _progress_bar(progress, width=30):
    progress = max(0.0, min(1.0, float(progress)))
    filled = int(round(progress * width))
    return "[{}{}]".format("#" * filled, "-" * (width - filled))


def format_startup_screen(health, logs=(), max_logs=10):
    """Return a bounded-height startup dashboard for terminal refreshes."""

    state = health.startup_state
    stage_status = _status_name(state.status, STARTUP_STATUS_NAMES)
    stage_name = state.stage_name or state.stage_id or "unknown"
    max_logs = max(0, int(max_logs))
    recent_logs = list(logs)[-max_logs:]
    lines = [
        "moma-patrol-system",
        "=" * 80,
        "STAGE: {}/{} {} ({})".format(
            state.stage_index,
            state.stage_total,
            stage_name,
            state.stage_id or "unknown",
        ),
        "STATUS: {}".format(stage_status),
        "PROGRESS: {} {:5.1f}%".format(
            _progress_bar(state.progress), state.progress * 100.0
        ),
        "WAITING: {}".format(state.waiting_for or "none"),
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


def format_health_progress(health):
    """Return concise, stage-focused log lines for a GetHealth response."""

    state = health.startup_state
    stage_status = _status_name(state.status, STARTUP_STATUS_NAMES)
    stage_name = state.stage_name or state.stage_id or "unknown"
    lines = [
        "[startup] stage {}/{} {} ({}) status={} progress={:.1f}%".format(
            state.stage_index,
            state.stage_total,
            stage_name,
            state.stage_id,
            stage_status,
            state.progress * 100.0,
        )
    ]
    if state.waiting_for:
        lines.append("[startup] waiting_for: {}".format(state.waiting_for))

    active_names = _active_component_names(state.waiting_for)
    for component in sorted(health.components, key=lambda item: item.name):
        if active_names and component.name not in active_names:
            continue
        status = _status_name(component.status, COMPONENT_STATUS_NAMES)
        detail = component.detail or "no detail"
        lines.append("[health] {} {}: {}".format(component.name, status, detail))
        if component.message_age > 0.0 or component.observed_rate > 0.0:
            lines.append(
                "[health] {} metrics: age={:.2f}s rate={:.2f}Hz".format(
                    component.name,
                    component.message_age,
                    component.observed_rate,
                )
            )
    if state.error:
        lines.append("[startup] error: {}".format(state.error))
    return lines
