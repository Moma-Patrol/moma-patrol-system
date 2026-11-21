from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
AUDIO_SCRIPT = ROOT / "moma_system_monitor" / "scripts" / "audio_announce.py"
PLAY_ONCE_SERVICE = ROOT / "robot_audio_player" / "srv" / "PlayOnce.srv"


def test_monitor_uses_non_looping_audio_service():
    source = AUDIO_SCRIPT.read_text()

    assert PLAY_ONCE_SERVICE.is_file()
    assert "/audio/play_once" in source
    assert "/audio/status" in source
    assert "StopAudio" not in source
    assert "SelectAudioFile" not in source
