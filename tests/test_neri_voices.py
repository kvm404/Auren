"""Neri's own little sounds: every voice has every clip, and the panel offers the voices the mascot knows."""
import json
import re
import struct
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
VOICES = REPO / "mascot/mascots/neri/voices"
SHELL = (REPO / "mascot/shell.qml").read_text()
CRIES = (REPO / "mascot/mascots/common/Cries.qml").read_text()
KNOWN = re.findall(r'"(\w+)"', re.search(r"string neriVoice: (\[.*?\])", SHELL).group(1))


def _clips():
    takes = {name: int(n) for name, n in re.findall(r"(\w+): (\d)", re.search(r"takes: \(\{(.*?)\}\)", CRIES).group(1))}
    said = {clip for call in re.findall(r"say\((.*)", CRIES + SHELL) for clip in re.findall(r'"(\w+)"', call.split(",")[0].split(")")[0])}
    return sorted({c for c in said if c not in takes} | {f"{c}-{i}" for c, n in takes.items() for i in range(1, n + 1)})


def test_the_panel_offers_the_voices_there_are():
    panel = (REPO / "omarchy-plugin/Panel.qml").read_text()
    offered = re.findall(r'value: "(\w+)"', re.search(r"neriVoices: \[(.*?)\n  \]", panel, re.S).group(1))
    assert offered == [*KNOWN, "off"]
    assert sorted(KNOWN) == sorted(d.name for d in VOICES.iterdir() if d.is_dir())


@pytest.mark.parametrize("voice", KNOWN)
def test_every_voice_has_every_clip(voice):
    assert sorted(f.stem for f in (VOICES / voice).glob("*.flac")) == _clips()
    for clip in (VOICES / voice).glob("*.flac"):
        head = clip.read_bytes()[:42]
        assert head[:4] == b"fLaC"
        bits = struct.unpack(">Q", head[18:26])[0]
        rate, samples = bits >> 44, bits & ((1 << 36) - 1)
        assert rate == 48000 and 0.15 < samples / rate < 1.6, clip.name


@pytest.mark.parametrize("voice", KNOWN)
def test_cry_contours_match_the_recordings(voice):
    data = (VOICES / "Contours.js").read_text()
    tracks = json.loads(data[data.index("{"):])
    for clip in (VOICES / voice).glob("*.flac"):
        track = tracks[f"{voice}/{clip.stem}"]
        samples = track["samples"]
        frames = int.from_bytes(clip.read_bytes()[18:26], "big") & ((1 << 36) - 1)
        assert len(samples) % 2 == 0 and abs(len(samples) * 0.01 - frames / 48000) <= 0.021
        assert all(0 <= v <= 100 for v in samples)
        assert max(samples[::2]) == 100 and len(set(samples[1::2])) > 1
        assert samples[2 * (track["accent"] // 20)] >= 50
