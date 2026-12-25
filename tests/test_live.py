import numpy as np

from auren import live


def test_describe_fills_in_arguments():
    assert live.describe("launch_app", {"app": "WhatsApp", "workspace": "3"}) == ("Opening WhatsApp", False)
    assert live.describe("click_at", {"x": 10, "y": 20, "target": "Allow button"}) == ("Clicking Allow button", True)


def test_describe_drops_missing_or_meaningless_arguments():
    assert live.describe("browser_click", {"target": "7"}) == ("Clicking on the page", False)
    assert live.describe("toggle", {}) == ("Switching", False)
    assert live.describe("some_new_tool", {}) == ("Working", False)


def test_every_tool_has_its_own_words():
    from auren.tools import TOOLS
    assert [name for name in TOOLS if name not in live._PHRASES] == []      # else it shows and says "Working"
    assert live.describe("spotify_play", {"action": "play", "query": "x"})[0] == "Finding it on Spotify"
    assert live.describe("spotify_play", {"action": "now_playing"})[0] == "Checking Spotify"
    assert live.describe("spotify_play", {"action": "open", "query": "spotify:playlist:1"})[0] == "Opening it in Spotify"


def test_loudness_scale():
    assert live.loudness(np.zeros(1000)) == 0.0
    quiet = live.loudness(0.005 * np.sin(np.arange(4410)))
    loud = live.loudness(0.3 * np.sin(np.arange(4410)))
    assert 0 < quiet < 0.3 < loud <= 1.0


def test_envelope_rate():
    assert len(live.envelope(np.zeros(44100), 44100)) == 20


def _sound(*parts, rate=24000):
    """A 40 ms sound of (Hz, loudness) tones."""
    t = np.arange(rate // 25) / rate
    return sum(loud * np.sin(2 * np.pi * hz * t) for hz, loud in parts).astype(np.float32)


def test_the_mouth_takes_the_shape_of_the_sound():
    """The tones sit where each sound's energy was measured in Auren's voices."""
    shape = {name: live.mouth(_sound(*tones), 24000) for name, tones in {
        "ah": [(220, 0.1), (800, 0.12), (1300, 0.08)], "ee": [(250, 0.2), (2600, 0.02)],
        "oo": [(300, 0.25), (800, 0.04)], "mm": [(220, 0.2)], "ss": [(6000, 0.1)]}.items()}
    jaw, lips = ({k: v[i] for k, v in shape.items()} for i in (0, 1))
    assert jaw["ah"] > 0.8 and jaw["mm"] < 0.05 and jaw["ss"] < 0.2
    assert 0.15 < jaw["ee"] < 0.6 and 0.15 < jaw["oo"] < 0.6
    assert lips["ee"] > 0.8 and lips["oo"] < 0.3


def test_the_mouth_is_shut_in_silence():
    assert live.mouth(np.zeros(960), 24000) == live.SHUT[1:]
    assert live.mouths(np.zeros(0), 24000, 25) == []
    assert live.mouths(np.zeros(1), 24000, 25) == [live.SHUT[1:]]


def test_level_file_is_rewritten_in_place(tmp_path):
    lv = live.Level(tmp_path / "level")
    lv.set(0.5)
    assert (tmp_path / "level").read_text() == "0.500 0.000 0.500\n"
    lv.set(2)                                   # clamped
    assert (tmp_path / "level").read_text() == "1.000 0.000 0.500\n"
    lv.set(0.5, 0.25, 1)
    assert (tmp_path / "level").read_text() == "0.500 0.250 1.000\n"
    lv.set(0)
    assert (tmp_path / "level").read_text() == "0.000 0.000 0.500\n"
