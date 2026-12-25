"""Desktop recording inputs. Resolve the saved choice again for each recording."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from collections import Counter
from urllib.parse import quote

from .config import MAC


def pipewire_inputs(objects: list) -> dict[str, str]:
    devices = {}
    for obj in objects:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = obj["info"]["props"]
        name = props.get("node.name")
        if (props.get("media.class") in ("Audio/Source", "Audio/Source/Virtual")
                and name and not name.endswith(".monitor") and not props.get("stream.monitor")):
            devices[quote(name, safe="")] = props.get("node.description") or props.get("node.nick") or name
    return devices


def inputs() -> dict[str, str]:
    try:
        command = [sys.executable, "-m", "auren.mac.audio"] if MAC else ["pw-dump"]
        data = json.loads(subprocess.check_output(command, timeout=3))
        return data if MAC else pipewire_inputs(data)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
        logging.getLogger("auren").warning("Couldn't list microphones: %s", e)
        return {}


def choices() -> list[dict]:
    devices = inputs()
    counts = Counter(devices.values())
    return [{"label": label if counts[label] == 1 else f"{label} ({key})", "value": key}
            for key, label in devices.items()]
