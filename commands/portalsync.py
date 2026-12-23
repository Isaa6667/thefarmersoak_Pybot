"""
Keeps Discord and the website's staff portal in step. There are no commands in here.

Website to Discord: when Management logs or revokes an action in the portal, the staff member gets a DM
and it's posted in PORTAL_LOG_CHANNEL_ID (or HR_LOG_CHANNEL_ID if that isn't set).
Discord to website: infractions, revokes, accepted appeals, promotions and demotions show up in the portal.

It checks every 20 seconds, and uses ROBLOX_API_KEY to sign in to the website (see portal.py).
"""
import time
from datetime import date

import aiohttp
import discord
from discord.ext import commands, tasks

import jsonfile
import portal
import settings
import style
from commands import hr

LOG_CHANNEL_ID = settings.number("PORTAL_LOG_CHANNEL_ID") or hr.LOG_CHANNEL_ID

TITLES = {
    "promotion": "You've been promoted",
    "demotion": "You've been demoted",
    "transfer": "You've moved department",
    "commendation": "You've received a commendation",
    "training": "Training completed",
    "verbal_warning": "You've received a verbal warning",
    "warning": "You've received a written warning",
    "strike": "You've received a strike",
    "loa": "Your leave of absence has been logged",
    "suspension": "You've been suspended",
    "reinstatement": "You've been reinstated",
    "termination": "Your employment has been terminated",
}


def uk_date(value: str | None) -> str | None:
    try:
        return date.fromisoformat(value or "").strftime("%d/%m/%Y")
    except ValueError:
        return value


def dates(ev: dict) -> str | None:
    start, end = uk_date(ev.get("effectiveAt")), uk_date(ev.get("expiresAt"))
    return f"{start} to {end}" if end else start


def notice(ev: dict) -> discord.Embed:
    """what the staff member is sent"""
    if ev["kind"] == "revoked":
        reason = f"\n\n**Reason:** {ev['revokeReason']}" if ev.get("revokeReason") else ""
        return hr.embed(f"{ev['label']} removed",
                        f"Your {ev['label'].lower()} at The Farmers Oak has been removed.{reason}", style.SUCCESS, log=True)
    e = hr.embed(TITLES.get(ev["type"], "Your staff record was updated"), ev["details"][:3500],
                 style.AMBER if ev.get("discipline") else style.GREEN, log=True)
    if dates(ev):
        e.add_field(name="Date", value=dates(ev))
    if ev.get("discipline"):
        e.add_field(name="Think this is wrong?", value="Message Management to talk about it.", inline=False)
    return e


def log_entry(ev: dict, user_id: int | None, told: bool) -> discord.Embed:
    revoked = ev["kind"] == "revoked"
    e = hr.embed(f"{ev['label']} {'revoked' if revoked else 'logged'} | Website", ev["details"][:3500],
                 style.SUCCESS if revoked else style.AMBER if ev.get("discipline") else style.GREEN, log=True)
    name = ev.get("robloxUsername") or "Unknown"
    profile = f"[{name}](https://www.roblox.com/users/{ev['robloxUserId']}/profile)"
    e.add_field(name="Staff member", value=f"<@{user_id}> ({profile})" if user_id else profile)
    e.add_field(name="By", value=ev.get("by") or "Unknown")
    if dates(ev):
        e.add_field(name="Date", value=dates(ev))
    if revoked:
        e.add_field(name="Why it was revoked", value=(ev.get("revokeReason") or "No reason given")[:1024], inline=False)
    if told:
        dm = "Sent"
    elif user_id:
        dm = "Couldn't DM them, their DMs are probably closed"
    else:
        dm = "Not sent, I can't find their Discord account. Add it on their portal profile."
    e.add_field(name="DM", value=dm, inline=False)
    return e


def linked_by_hand(roblox_id: str) -> int | None:
    """someone Management linked with /staff roblox"""
    for discord_id, account in hr.load()["roblox"].items():
        if str(account["id"]) == str(roblox_id):
            return int(discord_id)
    return None


class PortalSync(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None
        self.last_problem = None

    async def cog_load(self):
        if not portal.ENABLED:
            print("[portal] there's no ROBLOX_API_KEY or PORTAL_BOT_KEY, so the website and Discord aren't linked.")
            return
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        self.sync.start()

    async def cog_unload(self):
        self.sync.cancel()
        if self.session:
            await self.session.close()

    @tasks.loop(seconds=20)
    async def sync(self):
        # anything unexpected is caught too: an error would stop the loop for good
        try:
            await self.send()
            await self.receive()
            self.last_problem = None
        except Exception as e:
            problem = f"{type(e).__name__}: {e}"
            if problem != self.last_problem:  # say it once, not every 20 seconds
                print(f"[portal] {problem}")
            self.last_problem = problem

    @sync.before_loop
    async def before_sync(self):
        await self.bot.wait_until_ready()

    async def send(self):
        """Discord to website, in the order things happened"""
        while outgoing := portal.load()["outgoing"]:
            item = outgoing[0]
            try:
                await portal.request(self.session, item["method"], "/api/bot/actions", item["body"])
            except portal.PortalRefused as e:
                print(f"[portal] not added to the website ({item['body'].get('externalId')}): {e}")
            data = portal.load()  # read it again, a command may have added to it meanwhile
            data["outgoing"].pop(0)
            jsonfile.save(portal.DATA_FILE, data)

    async def receive(self):
        """website to Discord"""
        for ev in (await portal.request(self.session, "GET", "/api/bot/events"))["events"]:
            done = next((h for h in portal.load()["handled"] if h["id"] == ev["id"]), None)
            if done is None:
                done = {"id": ev["id"], "dmSent": await self.deliver(ev)}
                data = portal.load()
                data["handled"] = (data["handled"] + [done])[-200:]
                jsonfile.save(portal.DATA_FILE, data)  # before telling the portal, so nobody is DMed twice
            await portal.request(self.session, "POST", "/api/bot/events", done)

    async def deliver(self, ev: dict) -> bool:
        if ev["kind"] == "revoked" and ev.get("externalId"):
            await self.revoke_case(ev)
        user_id = int(ev["discordId"]) if ev.get("discordId") else linked_by_hand(ev["robloxUserId"])
        told = await hr.dm(self.bot, user_id, notice(ev)) if user_id else False
        await hr.post(self.bot, LOG_CHANNEL_ID, log_entry(ev, user_id, told))
        return told

    async def revoke_case(self, ev: dict):
        """an infraction given in Discord was revoked on the website, so close the case here too"""
        async with hr.lock:
            data = hr.load()
            for case, inf in data["infractions"].items():
                if portal.infraction_id(case, inf) == ev["externalId"] and inf["active"]:
                    inf.update(active=False, revoked_by=self.bot.user.id, revoked_at=time.time(),
                               revoke_reason=f"{ev.get('revokeReason') or 'No reason given'} "
                                             f"(by {ev.get('by') or 'Management'} on the website)")
                    jsonfile.save(hr.DATA_FILE, data)
                    return


async def setup(bot: commands.Bot):
    await bot.add_cog(PortalSync(bot))
