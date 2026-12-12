"""Reading settings from .env, where a setting can be missing, left blank (SOME_ID=) or have a note after it."""
import os


def text(name: str, default: str = "") -> str:
    """a setting with any '# note' after it taken off. Some hosts pass the whole line through, note and all."""
    raw = os.getenv(name, "")
    if " #" in raw or "\t#" in raw:
        raw = raw.split("#", 1)[0]
    raw = raw.strip().strip('"').strip("'").strip()
    return raw or default


def number(name: str, default: int = 0) -> int:
    raw = text(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"{name} in .env should be a number, but it's '{raw}'. Ignoring it.")
        return default
