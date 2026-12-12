"""Load and save the bot's JSON data files."""
import json
from pathlib import Path


def load(path: str, default: dict) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    for key, value in default.items():
        data.setdefault(key, value)
    return data


def save(path: str, data: dict) -> None:
    # write to a temp file first, so a crash mid-save can't wipe the real one
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
