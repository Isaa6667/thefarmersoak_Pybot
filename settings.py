"""Reading numbers from .env, where a setting can be missing or left blank (SOME_ID=)."""
import os


def number(name: str, default: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"{name} in .env should be a number, but it's '{raw}'. Ignoring it.")
        return default
