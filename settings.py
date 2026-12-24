"""
Reading the bot's settings.

    .env          secrets only: the bot token and API keys (see SECRETS)
    config.json   everything else. Edit it by hand or from the dashboard.

The first time the bot starts without a config.json it makes one, carrying over anything that was
in .env, so older setups keep working. What each setting is and its default live in schema.py.
"""
import copy
import json
import os
from pathlib import Path

from dotenv import load_dotenv

import jsonfile
import schema

FILE = Path("config.json")
SECRETS = ("DISCORD_TOKEN", "ROBLOX_API_KEY", "BLOXLINK_API_KEY", "PORTAL_BOT_KEY")

START_ENV = dict(os.environ)  # before .env is read, so a restart from the dashboard reads .env afresh
load_dotenv()

_config: dict | None = None


def _env(name: str) -> str:
    """a line from .env with any '# note' after it taken off. Some hosts pass the whole line through, note and all."""
    raw = os.getenv(name, "")
    if raw.lstrip().startswith("#"):
        return ""
    if " #" in raw or "\t#" in raw:
        raw = raw.split("#", 1)[0]
    return raw.strip().strip('"').strip("'").strip()


def _first_config() -> dict:
    """a new config.json, with whatever .env had"""
    old = {name: _env(name) for name in schema.FLAT}
    old["STAFF_ROLE_ID"] = old["STAFF_ROLE_ID"] or _env("BOOKINGS_STAFF_ROLE_ID")  # its old name
    config = {}
    for name, f in schema.FLAT.items():
        config[name] = copy.deepcopy(f.default)
        # RESERVATIONS_CHANNEL_ID=0 means "no link", which isn't the same as leaving it out
        if old[name]:
            try:
                config[name] = schema.clean(f, old[name])
            except schema.Invalid as e:
                print(f"{name} in .env {e}, so it wasn't carried over to config.json.")
    for s in schema.SECTIONS:
        if not s.flat:
            config[s.key] = {f.name: copy.deepcopy(f.default) for f in s.fields}
    return config


def config() -> dict:
    global _config
    if _config is not None:
        return _config
    try:
        data = json.loads(FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("it should start with { and end with }")
    except FileNotFoundError:
        data = _first_config()
        try:
            jsonfile.save(FILE, data)
            print("Made config.json from your .env. From now on only the bot token and API keys are read from .env.")
        except OSError as e:
            print(f"!! Couldn't save config.json ({e}). Changes made on the dashboard won't last.")
    except (OSError, ValueError) as e:
        # starting on defaults would quietly drop every role and security setting, so stop instead
        raise SystemExit(f"config.json can't be read: {e}\nFix that (often a missing comma or quote) and start the bot again.")
    for name in SECRETS:
        if data.get(name):
            print(f"!! {name} is in config.json. It's a secret: move it to .env. It's ignored where it is.")
    tickets = data.get("tickets")
    if isinstance(tickets, dict):
        for name, old in schema.OLD_PANEL.items():
            if tickets.get(name) == old:
                del tickets[name]  # never changed, so use the new default
        if not tickets.get("tags") and "close_reasons" not in tickets:
            tickets.pop("tags", None)  # from before there were ready-made replies
    _config = data
    return data


def text(name: str, default: str = "") -> str:
    if name in SECRETS:
        return _env(name) or default
    value = config().get(name)
    if value is None:
        return _env(name) or default  # a rarely used setting that isn't in schema.py
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    return str(value).strip() or default


def number(name: str, default: int = 0) -> int:
    raw = text(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"{name} in config.json should be a number, but it's '{raw}'. Ignoring it.")
        return default


def get(section: str) -> dict:
    """a whole section, like get("tickets")["max_open"], with defaults for anything missing or broken.
    Read it when you need it instead of keeping a copy, so dashboard changes work straight away."""
    s = schema.BY_KEY[section]
    saved = config() if s.flat else config().get(section)
    if not isinstance(saved, dict):
        saved = {}
    out = {}
    for f in s.fields:
        value = copy.deepcopy(f.default)
        if f.name in saved:
            try:
                value = schema.clean(f, saved[f.name])
            except schema.Invalid as e:
                print(f"config.json: {section} > {f.label} {e}. Using the default.")
        out[f.name] = value
    return out


def update(section: str, values: dict) -> list[str]:
    """check and save changes to a section. Returns the labels of what changed; raises schema.Invalid."""
    global _config
    s = schema.BY_KEY[section]
    before = get(section)
    after = {}
    for f in s.fields:
        if f.name in values:
            try:
                after[f.name] = schema.clean(f, values[f.name])
            except schema.Invalid as e:
                raise schema.Invalid(f"{f.label} {e}.")
    changed = [f.label for f in s.fields if f.name in after and after[f.name] != before[f.name]]
    if changed:
        new = copy.deepcopy(config())
        target = new if s.flat else new.setdefault(section, {})
        target.update(after)
        jsonfile.save(FILE, new)  # only used once it's safely saved
        _config = new
    return changed
