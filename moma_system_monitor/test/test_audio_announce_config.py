from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "moma_system_monitor" / "config" / "audio_announce.yaml"
AUDIO_DIR = ROOT / "robot_audio_player" / "audio"
EXPECTED_STAGES = (
    "environment",
    "sensors",
    "localization",
    "base_driver",
    "navigation_robot",
    "application",
    "patrol",
)


def test_every_startup_state_has_a_dedicated_audio_file():
    config = yaml.safe_load(CONFIG.read_text())
    stage_files = config["stage_files"]

    assert tuple(stage_files) == EXPECTED_STAGES
    assert len(set(stage_files.values())) == len(EXPECTED_STAGES)
    assert "complete" not in stage_files
    for filename in stage_files.values():
        assert (AUDIO_DIR / filename).is_file(), filename


def test_terminal_states_have_dedicated_audio_files():
    config = yaml.safe_load(CONFIG.read_text())

    assert config["ready_file"] != config["failed_file"]
    assert (AUDIO_DIR / config["ready_file"]).is_file()
    assert (AUDIO_DIR / config["failed_file"]).is_file()


def test_announcement_window_has_playback_startup_margin():
    config = yaml.safe_load(CONFIG.read_text())

    assert config["announce_duration_sec"] >= 6.5
