"""
Which Roblox account belongs to which Discord member, from people verifying with the bot (commands/verify.py)
or brought over from Bloxlink with /verification import. Saved in links_data.json.
"""
import time

import jsonfile

DATA_FILE = "links_data.json"


def load() -> dict:
    return jsonfile.load(DATA_FILE, {"links": {}})


def find(discord_id: int) -> tuple[int, str] | None:
    link = load()["links"].get(str(discord_id))
    return (int(link["id"]), link["name"]) if link else None


def owner(roblox_id: int) -> int | None:
    """the Discord member linked to a Roblox account"""
    return next((int(d) for d, link in load()["links"].items() if int(link["id"]) == int(roblox_id)), None)


def save(discord_id: int, roblox_id: int, name: str, source: str) -> int | None:
    """link them. A Roblox account belongs to one member at a time, so this returns who had it before, if anyone."""
    data = load()
    before = next((d for d, link in data["links"].items()
                   if int(link["id"]) == int(roblox_id) and d != str(discord_id)), None)
    if before:
        del data["links"][before]
    data["links"][str(discord_id)] = {"id": int(roblox_id), "name": name, "source": source, "at": int(time.time())}
    jsonfile.save(DATA_FILE, data)
    return int(before) if before else None


def remove(discord_id: int) -> bool:
    data = load()
    if data["links"].pop(str(discord_id), None) is None:
        return False
    jsonfile.save(DATA_FILE, data)
    return True
