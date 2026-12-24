"""Re-measure Neri's recordings after editing a FLAC. Needs ffmpeg, only here."""

import json
import math
import subprocess
from array import array
from pathlib import Path

voices = Path(__file__).with_name("voices")
rate = 16000
hop = rate // 50


def pitch(samples):
    # First strong autocorrelation peak, favouring the fundamental over a multiple of the period.
    corr = []
    for lag in range(5, 96):
        x, y = samples[:-lag], samples[lag:]
        norm = math.sqrt(math.sumprod(x, x) * math.sumprod(y, y))
        corr.append(math.sumprod(x, y) / max(1, norm))
    threshold = max(0.42, 0.85 * max(corr))
    for i in range(1, len(corr) - 1):
        if corr[i] >= threshold and corr[i - 1] <= corr[i] > corr[i + 1]:
            return math.log2(rate / (i + 5))
    return None


def measure(path):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    pcm = array("h", subprocess.check_output(cmd))
    frames = [pcm[i:i + hop] for i in range(0, len(pcm), hop)]
    rms = [math.sqrt(math.sumprod(x, x) / hop) for x in frames]
    peak = max(rms)
    # A soft knee keeps the little replies visible. Leave the gaps between syllables shut.
    level = [max(0, (v / peak - 0.07) / 0.93) ** 0.73 for v in rms]
    tone = [pitch(x) if v > 0.12 and len(x) > 100 else None for x, v in zip(frames, level, strict=True)]
    voiced = sorted(p for p in tone if p is not None)
    centre = voiced[len(voiced) // 2] if voiced else 0
    pairs = []
    for i, v in enumerate(level):
        nearby = sorted(p for p in tone[max(0, i - 1):i + 2] if p is not None)
        p = sum(nearby) / len(nearby) if nearby else centre
        pairs.extend([round(v * 100), round(max(0, min(100, 50 + (p - centre) * 70)))])
    # Aim the gesture at the first stressed syllable, even when the second is louder.
    first = next(i for i, v in enumerate(level) if v >= 0.5)
    accent = max(range(first, min(first + 6, len(level))), key=level.__getitem__)
    return {"accent": accent * 20 + 10, "samples": pairs}


if __name__ == "__main__":
    tracks = {f"{p.parent.name}/{p.stem}": measure(p) for p in sorted(voices.glob("*/*.flac"))}
    with (voices / "Contours.js").open("w") as out:
        out.write(".pragma library\n\n// measure-cries.py: first accent in ms, then loudness and relative pitch every 20 ms.\n")
        out.write("var tracks = {\n")
        out.write(",\n".join(f'  "{name}": {json.dumps(track, separators=(",", ":"))}' for name, track in tracks.items()))
        out.write("\n}\n")
