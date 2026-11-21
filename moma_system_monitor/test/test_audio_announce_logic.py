import sys
from pathlib import Path


PACKAGE_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(PACKAGE_SRC))

from moma_system_monitor.audio_logic import select_audio  # noqa: E402


STAGE_FILES = {"sensors": "startup_sensors.mp3"}


def test_ready_audio_is_only_announced_for_the_complete_stage():
    assert select_audio("sensors", 3, STAGE_FILES, "startup_complete.mp3", "startup_failed.mp3") == ("", None)
    assert select_audio("complete", 3, STAGE_FILES, "startup_complete.mp3", "startup_failed.mp3") == (
        "startup_complete.mp3",
        ("complete", "ready"),
    )


def test_stage_and_failed_audio_keep_their_existing_mapping():
    assert select_audio("sensors", 1, STAGE_FILES, "ready.mp3", "failed.mp3") == ("", None)
    assert select_audio("sensors", 2, STAGE_FILES, "ready.mp3", "failed.mp3") == (
        "startup_sensors.mp3",
        ("sensors", "waiting"),
    )
    assert select_audio("sensors", 6, STAGE_FILES, "ready.mp3", "failed.mp3") == (
        "failed.mp3",
        ("sensors", "failed"),
    )
