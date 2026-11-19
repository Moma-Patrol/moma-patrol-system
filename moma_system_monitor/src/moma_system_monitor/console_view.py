"""Deterministic text rendering for the terminal dashboard."""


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


class ConsoleView:
    def render(self, startup_state, components, diagnostics, terminal_size=(100, 30)):
        width, height = terminal_size
        width = max(40, width)
        lines = [
            "MOMA PATROL SYSTEM MONITOR".center(width),
            "=" * min(width, 96),
        ]
        if startup_state is None:
            lines.extend(["WAITING FOR MONITOR", "No startup state has been published yet."])
            return lines[:height]

        startup_status = _status_name(startup_state.status, STARTUP_STATUS_NAMES)
        lines.append("SYSTEM: {}".format(startup_status))
        lines.append(
            "CURRENT: [{}/{}] {} ({})".format(
                startup_state.stage_index,
                startup_state.stage_total,
                startup_state.stage_name or startup_state.stage_id,
                startup_state.stage_id,
            )
        )
        lines.append("PROGRESS: {:5.1f}%".format(startup_state.progress * 100.0))
        lines.append("")
        lines.append("COMPONENTS")
        lines.append("-" * min(width, 96))
        for component in sorted(components, key=lambda item: item.name):
            component_status = _status_name(component.status, COMPONENT_STATUS_NAMES)
            marker = "!" if component_status not in ("HEALTHY", "READY") else "+"
            lines.append("[{}] {:28} {:10} {}".format(marker, component.name, component_status, component.detail))
            for item in getattr(component, "metadata", [])[:3]:
                lines.append("    > {}".format(item))

        lines.append("")
        lines.append("WAITING: {}".format(startup_state.waiting_for or "none"))
        lines.append("ERROR: {}".format(startup_state.error or "none"))
        if diagnostics:
            lines.append("RECENT CHECKS")
            lines.extend("- {}".format(item) for item in diagnostics[-5:])
        lines.append("")
        lines.append("Press q to close dashboard")
        return [line[:width] for line in lines[:height]]
