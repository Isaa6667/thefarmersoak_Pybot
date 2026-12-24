"""
The web dashboard, for Landlords (and the server owner) only.

/dashboard     Landlords: get a private sign-in link. It works once and runs out in 5 minutes.

The bot serves it itself and prints the address in the console when it starts. There are no passwords:
Discord already knows who's a Landlord, so the link comes from there. The role is checked again on every
click, so taking it off someone locks them out straight away.

The address is plain http unless you put https in front of it (see the README).
"""
import asyncio
import hashlib
import ipaddress
import os
import secrets
import time
import traceback
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

import jsonfile
import links
import perms
import schema
import settings
import style

WEB = Path(__file__).resolve().parent.parent / "web"
SECTION = "Dashboard"
COOKIE = "oak_session"
LINK_LASTS, SESSION_LASTS = 5 * 60, 8 * 3600
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https://cdn.discordapp.com; "
                               "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
# transcripts are pages made from what members typed, so they get no scripts at all
TRANSCRIPT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def fail(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def find_port() -> int:
    if port := settings.number("DASHBOARD_PORT"):
        return port
    for name in ("SERVER_PORT", "PORT"):  # what game panels and app hosts call the port they give you
        if os.getenv(name, "").isdigit():
            return int(os.environ[name])
    return 8080


async def find_address(port: int) -> str:
    if url := settings.text("DASHBOARD_URL").rstrip("/"):
        return url if "://" in url else f"http://{url}"
    ip = os.getenv("SERVER_IP", "")
    try:
        known = ipaddress.ip_address(ip).is_global
    except ValueError:
        known = False
    if not known:
        ip = "localhost"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s:
                async with s.get("https://api.ipify.org") as r:
                    ip = str(ipaddress.ip_address((await r.text()).strip()))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            print("[dashboard] couldn't work out this machine's IP. Set DASHBOARD_URL in config.json.")
    return f"http://[{ip}]:{port}" if ":" in ip else f"http://{ip}:{port}"


class Dashboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.runner: web.AppRunner | None = None
        self.address = ""
        self.links: dict[str, tuple[int, float]] = {}     # sign-in link (hashed) -> (who, runs out)
        self.sessions: dict[str, tuple[int, float]] = {}  # cookie (hashed) -> (who, runs out)
        self.attempts: list[float] = []

    async def cog_load(self):
        app = web.Application(middlewares=[self.guard], client_max_size=256 * 1024)
        app.add_routes([
            web.get("/", self.page("index.html")), web.get("/login", self.page("login.html")),
            web.get("/app.js", self.page("app.js")), web.get("/login.js", self.page("login.js")),
            web.get("/style.css", self.page("style.css")),
            web.post("/api/login", self.login), web.post("/api/logout", self.logout),
            web.get("/api/state", self.state), web.get("/api/records", self.records),
            web.post("/api/settings/{section}", self.save_settings), web.post("/api/action/{name}", self.action),
            web.get(r"/transcripts/{num:\d+}/{file:index\.html|\d+\.(?:png|jpg|jpeg|gif|webp)}", self.transcript),
        ])
        port = find_port()
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, "0.0.0.0", port).start()
        except OSError as e:
            print(f"!! The dashboard couldn't start on port {port} ({e}). The rest of the bot is fine. "
                  "Set DASHBOARD_PORT in config.json to a port your host gives you.")
            await self.runner.cleanup()
            self.runner = None
            return
        self.address = await find_address(port)
        print("=" * 60 + f"\n  Dashboard: {self.address}\n  Sign in by typing /dashboard in Discord (Landlords only)\n" + "=" * 60, flush=True)

    async def cog_unload(self):
        if self.runner:
            await self.runner.cleanup()

    # ---------------- who's allowed
    def guild(self) -> discord.Guild | None:
        wanted = settings.number("GUILD_ID")
        return self.bot.get_guild(wanted) if wanted else next(iter(self.bot.guilds), None)

    def landlord(self, user_id: int) -> discord.Member | None:
        guild = self.guild()
        member = guild.get_member(user_id) if guild else None
        return member if member and perms.is_landlord(member) else None

    def signed_in(self, request: web.Request) -> discord.Member | None:
        token = request.cookies.get(COOKIE, "")
        user_id, ends = self.sessions.get(hashed(token), (0, 0)) if token else (0, 0)
        return self.landlord(user_id) if ends > time.time() else None

    @web.middleware
    async def guard(self, request: web.Request, handler):
        public = request.path in ("/login", "/login.js", "/style.css", "/api/login")
        member = None if public else self.signed_in(request)
        try:
            if not public and member is None:
                if request.path.startswith("/api/"):
                    response = fail(401, "You're signed out. Type /dashboard in Discord for a new link.")
                else:
                    response = web.Response(status=302, headers={"Location": "/login"})
            elif request.method == "POST" and request.headers.get("X-Dashboard") != "1":
                # other websites can't add this header, so they can't press buttons on a Landlord's behalf
                response = fail(403, "That request didn't come from the dashboard.")
            else:
                request["member"] = member
                response = await handler(request)
        except web.HTTPException as e:
            response = fail(e.status, e.reason)
        except Exception as e:
            print(f"[dashboard] {request.method} {request.path}: {type(e).__name__}: {e}")
            traceback.print_exception(e)
            response = fail(500, "Something went wrong. The bot's console has the details.")
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    async def log(self, member: discord.Member, title: str, details: str = ""):
        print(f"[dashboard] {member}: {title}. {details}")
        channel = member.guild.get_channel(settings.number("MOD_LOG_CHANNEL_ID"))
        if channel is None:
            return
        e = style.embed(title, details or None, section=SECTION, log=True)
        e.add_field(name="By", value=member.mention)
        try:
            await channel.send(embed=e)
        except discord.HTTPException as err:
            print(f"[dashboard] couldn't post in the log channel: {err}")

    # ---------------- signing in
    @app_commands.command(name="dashboard", description="Get a private link to the dashboard")
    @perms.landlord_only()
    async def dashboard(self, interaction: discord.Interaction):
        if not self.address:
            return await interaction.response.send_message("The dashboard isn't running. The bot's console says why.", ephemeral=True)
        if self.landlord(interaction.user.id) is None:
            return await interaction.response.send_message("The dashboard belongs to a different server.", ephemeral=True)
        now, token = time.time(), secrets.token_urlsafe(32)
        self.links = {k: v for k, v in self.links.items() if v[1] > now and v[0] != interaction.user.id}
        self.links[hashed(token)] = (interaction.user.id, now + LINK_LASTS)
        # after the # so it's never sent in a web address, where proxies could log it
        await interaction.response.send_message(
            f"Your sign-in link: <{self.address}/login#{token}>\nIt works once, for the next 5 minutes. Don't share it.", ephemeral=True)

    async def login(self, request: web.Request) -> web.Response:
        now = time.time()
        self.attempts = [t for t in self.attempts if now - t < 60]
        if len(self.attempts) >= 30:
            return fail(429, "Too many tries. Wait a minute.")
        self.attempts.append(now)
        body = await self.body(request)
        user_id, ends = self.links.pop(hashed(str(body.get("token", ""))), (0, 0))
        member = self.landlord(user_id) if ends > now else None
        if member is None:
            return fail(401, "That link has been used or has run out. Type /dashboard in Discord for a new one.")
        self.sessions = {k: v for k, v in self.sessions.items() if v[1] > now}
        token = secrets.token_urlsafe(32)
        self.sessions[hashed(token)] = (member.id, now + SESSION_LASTS)
        response = web.json_response({"ok": True})
        response.set_cookie(COOKIE, token, max_age=SESSION_LASTS, httponly=True, samesite="Strict", path="/",
                            secure=urlsplit(self.address).scheme == "https")
        await self.log(member, "Signed in to the dashboard")
        return response

    async def logout(self, request: web.Request) -> web.Response:
        self.sessions.pop(hashed(request.cookies.get(COOKIE, "")), None)
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

    # ---------------- pages
    @staticmethod
    def page(name: str):
        async def handler(_):
            return web.FileResponse(WEB / name)
        return handler

    async def transcript(self, request: web.Request) -> web.StreamResponse:
        file = Path("transcripts") / request.match_info["num"] / request.match_info["file"]
        if not file.is_file():
            raise web.HTTPNotFound(reason="There's no transcript for that ticket.")
        return web.FileResponse(file, headers={"Content-Security-Policy": TRANSCRIPT_CSP})

    @staticmethod
    async def body(request: web.Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(reason="That request didn't make sense.")
        return data

    # ---------------- what the page shows. IDs go as text: they're too big for JavaScript numbers
    async def state(self, request: web.Request) -> web.Response:
        guild, member = self.guild(), request["member"]
        sections = []
        for s in schema.SECTIONS:
            sections.append({"key": s.key, "title": s.title, "about": s.about, "restart": s.restart,
                             "fields": [asdict(f) for f in s.fields], "values": settings.get(s.key)})
        problems = []
        for name in self.bot.modules_on:
            check = getattr(self.bot.extensions.get(f"commands.{name}"), "problems", None)
            if check:
                problems += check(self.bot)
        if urlsplit(self.address).scheme != "https":
            problems.append("This page is plain http, so don't use it on public wifi. The README says how to add https")
        security = self.bot.get_cog("Security")
        return web.json_response({
            "me": {"name": member.display_name, "avatar": member.display_avatar.replace(size=64, static_format="png").url},
            "server": {"name": guild.name, "members": guild.member_count},
            "bot": {"name": str(self.bot.user), "started": int(self.bot.started.timestamp()),
                    "on": self.bot.modules_on, "off": self.bot.modules_off,
                    "raid": bool(security and security.raid_until > time.monotonic())},
            "problems": list(dict.fromkeys(problems)),
            "modules": sorted(set(self.bot.modules_on + self.bot.modules_off) - {"dashboard"}),
            "roles": [{"id": str(r.id), "name": r.name} for r in reversed(guild.roles) if not r.is_default()],
            "channels": [{"id": str(c.id), "name": c.name, "category": isinstance(c, discord.CategoryChannel)}
                         for c in guild.channels if isinstance(c, (discord.TextChannel, discord.CategoryChannel))],
            "sections": sections,
        })

    async def records(self, _) -> web.Response:
        guild = self.guild()

        def who(user_id) -> str:
            member = guild.get_member(int(user_id)) if user_id else None
            return str(member) if member else str(user_id or "")

        tickets = jsonfile.load("tickets_data.json", {"items": {}})["items"]
        cases = [c for c in jsonfile.load("moderation_data.json", {"cases": []})["cases"] if c["guild_id"] == guild.id]
        linked = links.load()["links"]
        return web.json_response({
            "tickets": [{"num": n, "type": t["type_name"], "opener": t["opener_name"], "status": t["status"],
                         "claimed": who(t["claimed_by"]), "opened": t["opened_at"], "reason": t["reason"], "rating": t["rating"],
                         "transcript": (Path("transcripts") / n / "index.html").is_file() and t["status"] == "closed"}
                        for n, t in reversed(tickets.items())][:300],
            "cases": [{"case": c["case"], "action": c["action"], "user": c["user_name"], "moderator": c["moderator_name"],
                       "reason": c["reason"], "at": c["timestamp"]} for c in reversed(cases[-300:])],
            "events": [{"at": e["at"], "title": e["title"], "details": e["details"], "user": e["user_name"]}
                       for e in reversed(jsonfile.load("security_data.json", {"events": []})["events"])],
            "links": [{"member": who(d), "roblox": link["name"], "id": str(link["id"]), "source": link["source"], "at": link["at"]}
                      for d, link in reversed(linked.items())][:500],
            "linked": len(linked),
        })

    # ---------------- changes
    async def save_settings(self, request: web.Request) -> web.Response:
        section, member = request.match_info["section"], request["member"]
        if section not in schema.BY_KEY:
            raise web.HTTPNotFound(reason="There's no section called that.")
        values = await self.body(request)
        try:
            if "LANDLORD_ROLE_ID" in values and member.id != member.guild.owner_id:
                new = {int(i) for i in schema.clean(schema.FLAT["LANDLORD_ROLE_ID"], values["LANDLORD_ROLE_ID"])}
                if not perms.has_any(member, new):
                    return fail(400, "That would lock you out. Keep a Landlord role that you have yourself.")
            changed = settings.update(section, values)
        except schema.Invalid as e:
            return fail(400, str(e))
        except OSError as e:
            return fail(500, f"config.json couldn't be saved: {e}")
        if changed:
            await self.log(member, f"Settings changed | {schema.BY_KEY[section].title}", ", ".join(changed)[:2000])
            if section == "tickets" and "tickets" in self.bot.modules_on:
                await self.bot.extensions["commands.tickets"].refresh_panels(self.bot)
        return web.json_response({"changed": changed, "values": settings.get(section)})

    async def action(self, request: web.Request) -> web.Response:
        name, member, body = request.match_info["name"], request["member"], await self.body(request)
        if name in ("ticket_panel", "verify_panel"):
            module = "tickets" if name == "ticket_panel" else "verify"
            if module not in self.bot.modules_on:
                return fail(400, "That part of the bot is switched off.")
            channel_id = str(body.get("channel", ""))
            channel = member.guild.get_channel(int(channel_id)) if channel_id.isdigit() else None
            if not isinstance(channel, discord.TextChannel):
                return fail(400, "Pick a channel first.")
            try:
                await self.bot.extensions[f"commands.{module}"].post_panel(channel)
            except discord.HTTPException as e:
                return fail(400, f"Discord wouldn't let me post that: {e.text or e}")
            await self.log(member, "Panel posted", f"{module.title()} in {channel.mention}")
            return web.json_response({"message": f"Posted in #{channel.name}."})
        if name == "close_ticket":
            if "tickets" not in self.bot.modules_on:
                return fail(400, "Tickets are switched off.")
            tickets = self.bot.extensions["commands.tickets"]
            try:
                await tickets.close_ticket(self.bot, str(body.get("num", "")), str(member),
                                           str(body.get("reason") or "").strip()[:500] or "No reason given")
            except tickets.TicketError as e:
                return fail(400, str(e))
            return web.json_response({"message": "Ticket closed."})
        if name == "raid_off":
            security = self.bot.get_cog("Security")
            if security:
                security.set_raid_mode(False)
                await self.log(member, "Raid mode turned off")
            return web.json_response({"message": "Raid mode is off."})
        if name == "restart":
            await self.log(member, "Bot restarted")
            self.restarting = asyncio.create_task(self.restart())
            return web.json_response({"message": "Restarting. You'll need a new link from /dashboard in about a minute."})
        raise web.HTTPNotFound(reason="There's no button called that.")

    async def restart(self):
        await asyncio.sleep(1)  # let the reply reach the browser
        self.bot.restart = True
        await self.bot.close()


async def setup(bot: commands.Bot):
    await bot.add_cog(Dashboard(bot))
