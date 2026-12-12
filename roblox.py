"""
Talking to Roblox with ROBLOX_API_KEY. Used by HR (group ranks) and game bans.

The key needs these permissions in Creator Hub > Open Cloud > API Keys, depending on what you use:
  group ranking   group:read, group:write
  game bans       universe.user-restriction:read, universe.user-restriction:write
"""
import asyncio
import os

import aiohttp

API_KEY = os.getenv("ROBLOX_API_KEY", "")
UNIVERSE_ID = os.getenv("ROBLOX_UNIVERSE_ID", "10774935156")


class RobloxError(Exception):
    pass


_session: aiohttp.ClientSession | None = None


async def _http() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
    return _session


async def request(method: str, url: str, keyed: bool = True, missing_ok: bool = False, **kw):
    """call Roblox, retrying when it's busy. Returns the JSON reply (None for a 404 if missing_ok)."""
    if keyed and not API_KEY:
        raise RobloxError("ROBLOX_API_KEY isn't set in .env.")
    s = await _http()
    headers = {"x-api-key": API_KEY} if keyed else {}
    for attempt in range(3):
        async with s.request(method, url, headers=headers, **kw) as r:
            if r.status == 429 or r.status >= 500:
                await asyncio.sleep(1 + attempt * 2)
                continue
            text = await r.text()
            if r.status == 404 and missing_ok:
                return None
            if r.status in (401, 403):
                raise RobloxError("Roblox said no. Check the API key has the permission this needs "
                                  "(see roblox.py) and that it's allowed to act on this.")
            if r.status >= 400:
                raise RobloxError(f"Roblox said {r.status}: {text[:150]}")
            return await r.json(content_type=None) if text else {}
    raise RobloxError("Roblox is busy, try again in a minute.")


async def find_user(username: str) -> tuple[int, str] | None:
    """a Roblox username (current or old) to (user id, current username)"""
    data = await request("POST", "https://users.roblox.com/v1/usernames/users", keyed=False,
                         json={"usernames": [username.strip()], "excludeBannedUsers": False})
    found = (data or {}).get("data") or []
    return (int(found[0]["id"]), found[0]["name"]) if found else None


async def close():
    if _session and not _session.closed:
        await _session.close()


# errors worth catching around any call in here
ERRORS = (RobloxError, aiohttp.ClientError, asyncio.TimeoutError)
