"""Pure startup audio selection and emergency-stop signal parsing rules."""

import re


class RecoveryEdges:
    """One failure edge, then one recovery after consecutive healthy samples."""
    def __init__(self, failed_event, recovered_event, samples=2):
        self.failed_event, self.recovered_event = failed_event, recovered_event
        self.samples = max(1, int(samples))
        self.reset()

    def reset(self):
        self.failed = False
        self.good_samples = 0

    def observe(self, fault):
        if fault is None:
            self.good_samples = 0
        elif fault:
            self.good_samples = 0
            if not self.failed:
                self.failed = True
                return self.failed_event
        elif self.failed:
            self.good_samples += 1
            if self.good_samples >= self.samples:
                self.reset()
                return self.recovered_event
        return None


class DetectorAudio:
    """Runtime HTTP failure/recovery edges, armed only after full startup."""
    def __init__(self, recovery_samples=2):
        self.recovery_samples = max(1, int(recovery_samples))
        self.initialized = False
        self.failed = False
        self.good_samples = 0

    def startup(self, stage_id, status):
        if stage_id == "environment":
            self.initialized = False
            self.failed = False
            self.good_samples = 0
        elif stage_id == "complete" and status in (3, 4):
            # Latch readiness: a later DEGRADED state must not mute alarms.
            self.initialized = True

    def observe(self, fault):
        if not self.initialized:
            return None
        if fault:
            self.good_samples = 0
            if not self.failed:
                self.failed = True
                return "detect_service_failed"
        elif self.failed:
            self.good_samples += 1
            if self.good_samples >= self.recovery_samples:
                self.failed = False
                self.good_samples = 0
                return "detect_service_recovered"
        return None


def parse_travel_error_codes(text):
    """Return both wheel-controller codes, or None for an unknown payload.

    A malformed or partial message must not re-arm an emergency announcement.
    """
    codes = {}
    for field in text.split(","):
        match = re.fullmatch(r"\s*Error_code([12])\s*:\s*(0x[0-9a-f]+)\s*", field, re.IGNORECASE)
        if not match or match.group(1) in codes:
            return None
        codes[match.group(1)] = int(match.group(2), 16)
    if set(codes) != {"1", "2"}:
        return None
    return tuple(codes[key] for key in ("1", "2"))


def parse_robot_alarm_ids(checks):
    """Read validated GetErrorID results from existing component health checks."""
    if any(check.startswith("robot_error:") for check in checks):
        return None
    alarm_ids = set()
    for check in checks:
        if check.startswith("robot:alarm:"):
            try:
                alarm_ids.update(int(value) for value in check[len("robot:alarm:"):].split(","))
            except ValueError:
                return None
    return alarm_ids


def select_audio(stage_id, status, stage_files, ready_file, failed_file):
    """Return ``(filename, deduplication_key)`` for a startup state.

    READY/HEALTHY is a per-stage status, so the completion file is reserved
    for the final ``complete`` stage only.
    """
    if status == 2:  # StartupState.WAITING
        file_path = stage_files.get(stage_id, "")
        return file_path, (stage_id, "waiting") if file_path else None
    if status in (3, 4) and stage_id == "complete":  # READY, HEALTHY
        return ready_file, (stage_id, "ready") if ready_file else None
    if status == 6:  # StartupState.FAILED
        return failed_file, (stage_id, "failed") if failed_file else None
    return "", None
