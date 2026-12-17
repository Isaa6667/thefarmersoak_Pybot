"""
Talking to the staff portal on the website. Used by HR (to send infractions and promotions there)
and commands/portalsync.py (which does the sending, and picks up what's logged on the website).

The bot signs in with a key worked out from ROBLOX_API_KEY, which the website has too, so there's nothing to
set up. If the two use different Roblox keys, set the same PORTAL_BOT_KEY in .env and in Cloudflare Pages.
"""
import asyncio
import hashlib
import hmac

import aiohttp

import jsonfile
import settings

URL = settings.text("PORTAL_URL", "https://thefarmersoak.co.uk").rstrip("/")
KEY_PURPOSE = b"farmers-oak-portal-bot-v1"
DATA_FILE = "portal_data.json"


def make_key() -> str:
    own = settings.text("PORTAL_BOT_KEY")
    shared = settings.text("ROBLOX_API_KEY")
    if own or len(shared) < 32:
        return own
    # one-way, so the Roblox key itself is never sent. functions/_shared/bot.js on the website does the same sum
    return hmac.new(shared.encode(), KEY_PURPOSE, hashlib.sha256).hexdigest()


KEY = make_key()
ENABLED = bool(KEY) and URL.startswith(("https://", "http://localhost", "http://127.0.0.1"))


class PortalError(Exception):
    """worth trying again later"""


class PortalRefused(PortalError):
    """the portal understood and said no, so trying again won't help"""


ERRORS = (PortalError, aiohttp.ClientError, asyncio.TimeoutError)


def load() -> dict:
    return jsonfile.load(DATA_FILE, {"outgoing": [], "handled": []})


def queue(method: str, body: dict) -> None:
    """save something for the portal. It's sent within a few seconds, and kept if the website is down."""
    if not ENABLED:
        return
    data = load()
    data["outgoing"].append({"method": method, "body": body})
    jsonfile.save(DATA_FILE, data)


async def request(session: aiohttp.ClientSession, method: str, path: str, body: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {KEY}", "User-Agent": "FarmersOakBot/1.0"}
    # no redirects: the key should only ever go to the address in PORTAL_URL
    async with session.request(method, URL + path, json=body, headers=headers, allow_redirects=False) as r:
        try:
            data = await r.json(content_type=None)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}
        if r.status in (400, 404) and data.get("error"):
            raise PortalRefused(data["error"])
        if r.status >= 300 or not data.get("ok"):
            raise PortalError(f"the portal said {r.status}: {data.get('error', 'no reason given')}")
        return data


# ---------------------------------------------------------------- what HR sends
def infraction_id(case, inf: dict) -> str:
    # the time is in there so a new case #1 can't be mixed up with an old one if hr_data.json is ever reset
    return f"infraction:{case}:{int(inf['at'])}"


def send_action(external_id: str, kind: str, roblox_id: int, reason: str, by, at: float) -> None:
    queue("POST", {"externalId": external_id, "type": kind, "robloxUserId": str(roblox_id), "details": reason,
                   "actorId": str(by.id), "actorName": by.display_name, "at": at})


def send_revoke(external_id: str, reason: str, by) -> None:
    queue("PATCH", {"externalId": external_id, "reason": reason, "actorId": str(by.id), "actorName": by.display_name})
