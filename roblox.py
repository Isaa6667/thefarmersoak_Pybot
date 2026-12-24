"""
Talking to Roblox with ROBLOX_API_KEY. Used by HR (group ranks) and game bans.

The key needs these permissions in Creator Hub > Open Cloud > API Keys, depending on what you use:
  group ranking   group:read, group:write
  game bans       universe.user-restriction:read, universe.user-restriction:write

Members link their account with /verify (see links.py), through Bloxlink or on their own. Bloxlink needs
BLOXLINK_API_KEY and stops answering if it leaves the server.
"""
import asyncio

import aiohttp

import links
import settings

API_KEY = settings.text("ROBLOX_API_KEY")
UNIVERSE_ID = settings.text("ROBLOX_UNIVERSE_ID", "10774935156")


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


async def username(user_id: int) -> str:
    data = await request("GET", f"https://users.roblox.com/v1/users/{user_id}", keyed=False, missing_ok=True)
    return (data or {}).get("name") or str(user_id)


BLOXLINK_KEY = settings.text("BLOXLINK_API_KEY")


async def from_bloxlink(guild_id: int, discord_id: int) -> tuple[int, str] | None:
    """the Roblox account someone verified with Bloxlink in this server, as (user id, username)"""
    if not BLOXLINK_KEY:
        return None
    s = await _http()
    url = f"https://api.blox.link/v4/public/guilds/{guild_id}/discord-to-roblox/{discord_id}"
    async with s.get(url, headers={"Authorization": BLOXLINK_KEY}) as r:
        try:
            data = await r.json(content_type=None) or {}
        except ValueError:
            raise RobloxError(f"Bloxlink sent back something odd ({r.status}).")
        if r.status == 404:
            return None  # not verified with Bloxlink
        if r.status >= 400:
            raise RobloxError(f"Bloxlink said {r.status}: {data.get('error', '')}")
        if not data.get("robloxID"):
            return None
    roblox_id = int(data["robloxID"])
    return roblox_id, await username(roblox_id)


async def linked_account(guild_id: int, discord_id: int) -> tuple[int, str] | None:
    """someone's Roblox account. Bloxlink's answer wins when it's how people verify, otherwise who they verified as here."""
    saved = links.find(discord_id)
    if saved and not using_bloxlink():
        return saved
    try:
        return await from_bloxlink(guild_id, discord_id) or saved
    except ERRORS:
        if saved:
            return saved  # Bloxlink is down or busy
        raise


def using_bloxlink() -> bool:
    return bool(BLOXLINK_KEY) and settings.get("verify")["method"] == "bloxlink"


async def profile(user_id: int) -> dict:
    """a Roblox user's public profile: name, displayName and description (their About)"""
    return await request("GET", f"https://users.roblox.com/v1/users/{user_id}", keyed=False, missing_ok=True) or {}


async def close():
    if _session and not _session.closed:
        await _session.close()


# errors worth catching around any call in here
ERRORS = (RobloxError, aiohttp.ClientError, asyncio.TimeoutError)
