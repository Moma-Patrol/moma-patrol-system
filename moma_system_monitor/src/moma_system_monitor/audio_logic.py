"""Pure startup-state to audio-file selection rules."""


def select_audio(stage_id, status, stage_files, ready_file, failed_file):
    """Return ``(filename, deduplication_key)`` for a startup state.

    READY/HEALTHY is a per-stage status, so the completion file is reserved
    for the final ``complete`` stage only.
    """
    if status in (1, 2):  # StartupState.STARTING, WAITING
        file_path = stage_files.get(stage_id, "")
        return file_path, (stage_id, "started") if file_path else None
    if status in (3, 4) and stage_id == "complete":  # READY, HEALTHY
        return ready_file, (stage_id, "ready") if ready_file else None
    if status == 6:  # StartupState.FAILED
        return failed_file, (stage_id, "failed") if failed_file else None
    return "", None
