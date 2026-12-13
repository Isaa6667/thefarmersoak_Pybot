"""Load and save the bot's JSON data files."""
import json
import time
from pathlib import Path


def load(path: str, default: dict) -> dict:
    file = Path(path)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("it doesn't hold the right kind of data")
    except FileNotFoundError:
        return default  # first run: nothing saved yet
    except (OSError, ValueError) as e:
        move_aside(file, e)
        return default
    for key, value in default.items():
        data.setdefault(key, value)
    return data


def move_aside(path, error) -> None:
    """a data file is there but damaged. Move it aside instead of starting empty on top of it,
    or the next save would overwrite the real records for good."""
    file = Path(path)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    broken = file.with_name(f"{file.name}.broken-{stamp}")
    n = 1
    while broken.exists():  # never overwrite an earlier copy
        n += 1
        broken = file.with_name(f"{file.name}.broken-{stamp}-{n}")
    try:
        file.replace(broken)
        where = f"moved it to {broken.name} so nothing is lost"
    except OSError:
        where = "couldn't move it aside either"
    print(f"!! {file.name} is damaged ({error}). Starting from empty and {where}. "
          f"Fix that file and put it back (with the bot stopped) to get the old data back.")


def save(path: str, data: dict) -> None:
    # write to a temp file first, so a crash mid-save can't wipe the real one
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
