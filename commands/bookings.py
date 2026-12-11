"""
Table bookings for The Farmers Oak, shared with the in-game booking laptop on the front podium.

The game saves every booking as its own Roblox data store entry (data store FarmersOakBookings_v1,
key 2026-12-11_1930_T04_ab12cd). This cog reads and writes those same entries through Roblox Open Cloud,
so a booking made here shows up on the laptop straight away, and a booking made on the laptop is posted
in the bookings channel within a minute.

Commands
  /book                      anyone: book a table (picks a free table if you don't choose one)
  /bookings list [date]      staff: everything booked on a day
  /bookings free date time   staff: which tables are free at that time
  /bookings cancel code      staff, or the person who booked it on Discord
  /bookings mine             your upcoming Discord bookings

.env
  ROBLOX_API_KEY          Open Cloud key (see BOOKINGS_SETUP.md for the permissions it needs)
  ROBLOX_UNIVERSE_ID      10774935156
  BOOKINGS_CHANNEL_ID     channel where new / cancelled bookings are posted
  BOOKINGS_STAFF_ROLE_ID  role that can list / cancel any booking (falls back to MANAGEMENT_ROLE_ID)
  PUBLIC_BOOKINGS         "true" (default) lets everyone use /book, "false" = staff only
"""

import asyncio
import json
import os
import re
import secrets
from datetime import date as Date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

# ------------------------------------------------------------------ settings (keep in step with BookingConfig in the game)
API_KEY = os.getenv("ROBLOX_API_KEY", "")
UNIVERSE_ID = os.getenv("ROBLOX_UNIVERSE_ID", "10774935156")
DATASTORE = os.getenv("BOOKINGS_DATASTORE", "FarmersOakBookings_v1")
TOPIC = "FarmersOakBookings"
BOOKINGS_CHANNEL_ID = int(os.getenv("BOOKINGS_CHANNEL_ID", "0"))
STAFF_ROLE_ID = int(os.getenv("BOOKINGS_STAFF_ROLE_ID") or os.getenv("MANAGEMENT_ROLE_ID") or "0")
PUBLIC_BOOKINGS = os.getenv("PUBLIC_BOOKINGS", "true").lower() == "true"

UK = ZoneInfo("Europe/London")
OPEN_TIME = "11:00"
LAST_BOOKING = "21:30"
BOOKING_LENGTH = 120  # minutes a table is held
MAX_PARTY = 12
DAYS_AHEAD = 90
# table number -> seats (same list as BookingConfig.TABLES)
TABLES = {1: 4, 2: 4, 3: 4, 4: 4, 6: 4, 7: 2, 8: 2, 9: 4, 10: 6, 11: 6, 12: 4, 13: 4, 14: 6, 15: 4, 16: 4}

GREEN = discord.Colour(0x355E3B)
RED = discord.Colour(0xBE3C32)
SEEN_FILE = "bookings_seen.json"
KEY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})_T(\d+)_(\w+)$")
STATUS = {"booked": "Booked", "seated": "Seated", "done": "Finished", "noshow": "No-show"}

BASE = f"https://apis.roblox.com/cloud/v2/universes/{UNIVERSE_ID}"
ENTRIES = f"{BASE}/data-stores/{quote(DATASTORE, safe='')}/entries"


# ------------------------------------------------------------------ helpers
def to_minutes(hhmm: str):
    m = re.match(r"^(\d{1,2})[:.]?(\d{2})$", hhmm.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def from_minutes(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}"


def uk_today() -> Date:
    return datetime.now(UK).date()


def parse_date(text: str):
    """today / tomorrow / 2026-12-24 / 24/12 / 24/12/2026"""
    t = text.strip().lower()
    today = uk_today()
    if t in ("today", "tonight"):
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    try:
        return Date.fromisoformat(t)
    except ValueError:
        pass
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?$", t)
    if m:
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else today.year
        if y < 100:
            y += 2000
        try:
            result = Date(y, mo, d)
        except ValueError:
            return None
        if not m.group(3) and result < today:  # "24/01" in December means next year
            result = Date(y + 1, mo, d)
        return result
    return None


def parse_key(key: str):
    m = KEY_RE.match(key)
    if not m:
        return None
    return {"date": m.group(1), "time": f"{m.group(2)}:{m.group(3)}", "table": int(m.group(4)), "code": m.group(5)}


def make_key(day: str, time: str, table: int, code: str) -> str:
    return f"{day}_{time.replace(':', '')}_T{table:02d}_{code}"


def pretty_date(day: str) -> str:
    d = Date.fromisoformat(day)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


def clean(text: str, limit: int) -> str:
    text = re.sub(r"[\x00-\x1f<>@`]", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def clashes(bookings, time: str, table: int, ignore=None):
    t = to_minutes(time)
    for b in bookings:
        if b["id"] == ignore or b["table"] != table or b.get("status") in ("noshow", "done"):
            continue
        if abs(to_minutes(b["time"]) - t) < BOOKING_LENGTH:
            return b
    return None


def is_staff(member) -> bool:
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator:
        return True
    return STAFF_ROLE_ID != 0 and any(r.id == STAFF_ROLE_ID for r in member.roles)


def staff_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if is_staff(interaction.user):
            return True
        raise app_commands.CheckFailure("Only staff can use this command.")
    return app_commands.check(predicate)


def booking_line(b) -> str:
    who = b.get("name", "?")
    src = " · Discord" if b.get("source") == "discord" else ""
    notes = f" — {b['notes']}" if b.get("notes") else ""
    status = STATUS.get(b.get("status"), "Booked")
    return f"`{b['time']}` **T{b['table']}** {who} ({b.get('party', '?')}) · {status}{src} · `{b['code']}`{notes}"


# ------------------------------------------------------------------ Open Cloud
class RobloxError(Exception):
    pass


class BookingStore:
    def __init__(self):
        self.session: aiohttp.ClientSession | None = None

    async def http(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(headers={"x-api-key": API_KEY}, timeout=aiohttp.ClientTimeout(total=20))
        return self.session

    async def request(self, method: str, url: str, **kw):
        if not API_KEY:
            raise RobloxError("ROBLOX_API_KEY is not set in .env")
        s = await self.http()
        for attempt in range(3):
            async with s.request(method, url, **kw) as r:
                if r.status == 429 or r.status >= 500:
                    await asyncio.sleep(1 + attempt * 2)
                    continue
                if r.status == 404:
                    return None
                text = await r.text()
                if r.status >= 400:
                    raise RobloxError(f"Roblox said {r.status}: {text[:200]}")
                return json.loads(text) if text else {}
        raise RobloxError("Roblox is busy, try again in a minute.")

    async def list_keys(self, prefix: str) -> list[str]:
        keys, token = [], None
        while True:
            params = {"maxPageSize": "256", "filter": f'id.startsWith("{prefix}")'}
            if token:
                params["pageToken"] = token
            data = await self.request("GET", ENTRIES, params=params) or {}
            for e in data.get("dataStoreEntries", []):
                key = e.get("id") or e.get("path", "").rsplit("/", 1)[-1]
                if key:
                    keys.append(key)
            token = data.get("nextPageToken")
            if not token:
                return keys

    async def get(self, key: str):
        data = await self.request("GET", f"{ENTRIES}/{quote(key, safe='')}")
        if not data:
            return None
        value = data.get("value")
        if isinstance(value, str):  # just in case the value came back as a JSON string
            try:
                value = json.loads(value)
            except ValueError:
                return None
        if not isinstance(value, dict):
            return None
        info = parse_key(key)
        value.update(id=key, date=info["date"], time=info["time"], table=info["table"], code=info["code"])
        value.setdefault("status", "booked")
        return value

    async def put(self, key: str, value: dict):
        await self.request("PATCH", f"{ENTRIES}/{quote(key, safe='')}", params={"allowMissing": "true"}, json={"value": value})

    async def delete(self, key: str):
        await self.request("DELETE", f"{ENTRIES}/{quote(key, safe='')}")

    async def day(self, day: str) -> list[dict]:
        keys = await self.list_keys(day + "_")
        values = await asyncio.gather(*(self.get(k) for k in keys))
        out = [v for v in values if v]
        out.sort(key=lambda b: (b["time"], b["table"]))
        return out

    async def find_code(self, code: str):
        """find a booking by its 6 letter code, looking from today up to DAYS_AHEAD"""
        code = code.strip().lower()
        for prefix in months_ahead():
            for key in await self.list_keys(prefix):
                info = parse_key(key)
                if info and info["code"] == code:
                    return key
        return None

    async def publish(self, day: str):
        """tell live game servers to refresh that day (the laptop updates straight away)"""
        try:
            await self.request("POST", f"{BASE}:publishMessage", json={"topic": TOPIC, "message": day})
        except RobloxError as e:
            print(f"[bookings] publish failed: {e}")


def months_ahead() -> list[str]:
    today = uk_today()
    months, d = [], today.replace(day=1)
    end = today + timedelta(days=DAYS_AHEAD)
    while d <= end:
        months.append(d.strftime("%Y-%m-"))
        d = (d + timedelta(days=32)).replace(day=1)
    return months


# ------------------------------------------------------------------ cog
class Bookings(commands.GroupCog, group_name="bookings", group_description="Table bookings (synced with the game)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = BookingStore()
        self.seen: dict[str, dict] | None = None
        self.lock = asyncio.Lock()
        self.watch.start()

    async def cog_unload(self):
        self.watch.cancel()
        if self.store.session:
            await self.store.session.close()

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        msg = str(error.original) if isinstance(error, app_commands.CommandInvokeError) else str(error)
        if interaction.response.is_done():
            await interaction.followup.send(f"⚠️ {msg}", ephemeral=True)
        else:
            await interaction.response.send_message(f"⚠️ {msg}", ephemeral=True)

    # ---------------------------------------------------------- posting to the bookings channel
    async def post(self, embed: discord.Embed):
        if not BOOKINGS_CHANNEL_ID:
            return
        channel = self.bot.get_channel(BOOKINGS_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(BOOKINGS_CHANNEL_ID)
            except discord.HTTPException:
                return
        await channel.send(embed=embed)

    def booking_embed(self, title: str, b: dict, colour=GREEN) -> discord.Embed:
        e = discord.Embed(title=title, colour=colour)
        e.add_field(name="Name", value=b.get("name", "?"))
        e.add_field(name="When", value=f"{pretty_date(b['date'])} at {b['time']}")
        e.add_field(name="Table", value=f"Table {b['table']} · {b.get('party', '?')} guests")
        if b.get("notes"):
            e.add_field(name="Notes", value=b["notes"], inline=False)
        where = f"Discord ({b.get('discordUser', '?')})" if b.get("source") == "discord" else f"In game by {b.get('by', '?')}"
        e.add_field(name="Booked", value=where)
        e.add_field(name="Code", value=f"`{b['code']}`")
        e.set_footer(text="The Farmers Oak")
        return e

    # ---------------------------------------------------------- watch for in-game changes
    def load_seen(self):
        try:
            with open(SEEN_FILE) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save_seen(self):
        with open(SEEN_FILE, "w") as f:
            json.dump(self.seen, f)

    @tasks.loop(seconds=60)
    async def watch(self):
        if not API_KEY:
            return
        async with self.lock:
            try:
                keys = []
                for prefix in months_ahead():
                    keys += await self.store.list_keys(prefix)
            except (RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                print(f"[bookings] watch failed: {e}")
                return
            today = uk_today().isoformat()
            current = set(keys)
            if self.seen is None:
                self.seen = self.load_seen()
                if self.seen is None:  # first run ever: remember what's there, don't post it all
                    self.seen = {k: {} for k in current}
                    self.save_seen()
                    return
            for key in sorted(current - set(self.seen)):
                b = await self.store.get(key)
                if not b:
                    continue
                self.seen[key] = {"name": b.get("name"), "source": b.get("source")}
                if b.get("source") != "discord":
                    await self.post(self.booking_embed("📅 New booking (made in game)", b))
            for key in sorted(set(self.seen) - current):
                info = parse_key(key)
                old = self.seen.pop(key)
                if info and info["date"] >= today:  # dropped off because it was cancelled or moved, not because it's in the past
                    moved = any(parse_key(k) and parse_key(k)["code"] == info["code"] for k in current)
                    if not moved:
                        b = {**info, "name": old.get("name", "?"), "source": old.get("source")}
                        e = discord.Embed(
                            title="❌ Booking cancelled",
                            description=f"{b['name']} · {pretty_date(b['date'])} at {b['time']} · Table {b['table']} · `{b['code']}`",
                            colour=RED,
                        )
                        await self.post(e)
            self.save_seen()

    @watch.before_loop
    async def before_watch(self):
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------- commands
    async def make_booking(self, interaction: discord.Interaction, when: str, time: str, party: int, name: str, table: int | None, notes: str | None):
        if not PUBLIC_BOOKINGS and not is_staff(interaction.user):
            raise app_commands.CheckFailure("Bookings are made by staff. Ask a member of staff to book for you.")
        await interaction.response.defer(ephemeral=True)
        d = parse_date(when)
        today = uk_today()
        if not d:
            raise app_commands.AppCommandError("I couldn't read that date. Try `today`, `tomorrow`, `24/12` or `2026-12-24`.")
        if d < today:
            raise app_commands.AppCommandError("That date is in the past.")
        if d > today + timedelta(days=DAYS_AHEAD):
            raise app_commands.AppCommandError(f"You can book up to {DAYS_AHEAD} days ahead.")
        mins = to_minutes(time)
        if mins is None or mins % 5:
            raise app_commands.AppCommandError("Give the time like `19:30`.")
        if not to_minutes(OPEN_TIME) <= mins <= to_minutes(LAST_BOOKING):
            raise app_commands.AppCommandError(f"Bookings are between {OPEN_TIME} and {LAST_BOOKING}.")
        if d == today and mins < datetime.now(UK).hour * 60 + datetime.now(UK).minute:
            raise app_commands.AppCommandError("That time has already passed today.")
        if not 1 <= party <= MAX_PARTY:
            raise app_commands.AppCommandError(f"Party size must be 1 to {MAX_PARTY}.")
        name = clean(name, 40)
        if not name:
            raise app_commands.AppCommandError("Give a name for the booking.")
        notes = clean(notes or "", 120)
        day, hhmm = d.isoformat(), from_minutes(mins)

        async with self.lock:
            bookings = await self.store.day(day)
            if table is not None:
                if table not in TABLES:
                    raise app_commands.AppCommandError(f"There's no table {table}. Tables: {', '.join(map(str, TABLES))}.")
                clash = clashes(bookings, hhmm, table)
                if clash:
                    raise app_commands.AppCommandError(f"Table {table} is already booked at {clash['time']}. Try `/bookings free` or leave the table blank.")
            else:
                # smallest free table that fits the party
                free = [t for t, seats in sorted(TABLES.items(), key=lambda x: (x[1], x[0])) if seats >= party and not clashes(bookings, hhmm, t)]
                if not free:
                    raise app_commands.AppCommandError(f"Sorry, there's no free table for {party} at {hhmm} on {pretty_date(day)}.")
                table = free[0]

            code = secrets.token_hex(3)
            key = make_key(day, hhmm, table, code)
            value = {
                "name": name, "party": party, "notes": notes, "status": "booked",
                "source": "discord", "by": f"discord:{interaction.user.name}",
                "discordUser": interaction.user.display_name, "discordId": str(interaction.user.id),
                "created": int(datetime.now().timestamp()), "date": day, "time": hhmm, "table": table,
            }
            await self.store.put(key, value)
            if self.seen is not None:
                self.seen[key] = {"name": name, "source": "discord"}
                self.save_seen()
        await self.store.publish(day)

        b = {**value, "id": key, "code": code}
        await interaction.followup.send(embed=self.booking_embed("✅ Table booked", b), ephemeral=True)
        await self.post(self.booking_embed("📅 New booking (Discord)", b))

    @app_commands.command(name="add", description="Book a table (staff can book for anyone)")
    @app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24", time="e.g. 19:30", party="number of guests",
                           name="name / Roblox username for the booking", table="leave blank to pick a free table", notes="optional")
    async def add(self, interaction: discord.Interaction, when: str, time: str, party: int, name: str,
                  table: int | None = None, notes: str | None = None):
        await self.make_booking(interaction, when, time, party, name, table, notes)

    @app_commands.command(name="list", description="Show every booking on a day")
    @app_commands.describe(when="today (default), tomorrow, 24/12 or 2026-12-24")
    @staff_only()
    async def list_(self, interaction: discord.Interaction, when: str = "today"):
        await interaction.response.defer(ephemeral=True)
        d = parse_date(when)
        if not d:
            raise app_commands.AppCommandError("I couldn't read that date.")
        bookings = await self.store.day(d.isoformat())
        e = discord.Embed(title=f"Bookings · {pretty_date(d.isoformat())}", colour=GREEN)
        if not bookings:
            e.description = "Nothing booked yet."
        else:
            guests = sum(int(b.get("party", 0)) for b in bookings if b.get("status") != "noshow")
            e.description = "\n".join(booking_line(b) for b in bookings)[:4000]
            e.set_footer(text=f"{len(bookings)} bookings · {guests} guests · The Farmers Oak")
        await interaction.followup.send(embed=e, ephemeral=True)

    @app_commands.command(name="free", description="Which tables are free at a time")
    @app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24", time="e.g. 19:30")
    @staff_only()
    async def free(self, interaction: discord.Interaction, when: str, time: str):
        await interaction.response.defer(ephemeral=True)
        d, mins = parse_date(when), to_minutes(time)
        if not d or mins is None:
            raise app_commands.AppCommandError("Give a date and a time like `19:30`.")
        bookings = await self.store.day(d.isoformat())
        rows = []
        for t, seats in TABLES.items():
            clash = clashes(bookings, from_minutes(mins), t)
            rows.append(f"🔴 T{t} ({seats}) booked {clash['time']} – {clash.get('name', '?')}" if clash else f"🟢 T{t} ({seats}) free")
        e = discord.Embed(title=f"Tables at {from_minutes(mins)} · {pretty_date(d.isoformat())}", description="\n".join(rows), colour=GREEN)
        await interaction.followup.send(embed=e, ephemeral=True)

    @app_commands.command(name="cancel", description="Cancel a booking by its code")
    @app_commands.describe(code="the 6 letter code from the booking message")
    async def cancel(self, interaction: discord.Interaction, code: str):
        await interaction.response.defer(ephemeral=True)
        key = await self.store.find_code(code)
        if not key:
            raise app_commands.AppCommandError("I couldn't find an upcoming booking with that code.")
        b = await self.store.get(key)
        if not b:
            raise app_commands.AppCommandError("That booking no longer exists.")
        if not is_staff(interaction.user) and b.get("discordId") != str(interaction.user.id):
            raise app_commands.CheckFailure("You can only cancel bookings you made.")
        async with self.lock:
            await self.store.delete(key)
            if self.seen is not None:
                self.seen.pop(key, None)
                self.save_seen()
        await self.store.publish(b["date"])
        await interaction.followup.send(f"Cancelled: {booking_line(b)}", ephemeral=True)
        await self.post(discord.Embed(
            title="❌ Booking cancelled",
            description=f"{b.get('name')} · {pretty_date(b['date'])} at {b['time']} · Table {b['table']} · cancelled by {interaction.user.display_name}",
            colour=RED,
        ))

    @app_commands.command(name="mine", description="Your upcoming bookings made on Discord")
    async def mine(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        today = uk_today().isoformat()
        found = []
        for prefix in months_ahead():
            for key in await self.store.list_keys(prefix):
                info = parse_key(key)
                if info and info["date"] >= today:
                    b = await self.store.get(key)
                    if b and b.get("discordId") == str(interaction.user.id):
                        found.append(b)
        if not found:
            await interaction.followup.send("You have no upcoming bookings. Use `/book` to make one.", ephemeral=True)
            return
        found.sort(key=lambda b: (b["date"], b["time"]))
        lines = [f"**{pretty_date(b['date'])}** " + booking_line(b) for b in found]
        await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)


# /book as a short top-level command for customers
@app_commands.command(name="book", description="Book a table at The Farmers Oak")
@app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24", time="e.g. 19:30", party="number of guests",
                       name="your Roblox username", table="leave blank and we'll pick one", notes="anything we should know")
async def book(interaction: discord.Interaction, when: str, time: str, party: int, name: str,
               table: int | None = None, notes: str | None = None):
    cog: Bookings = interaction.client.get_cog("Bookings")
    try:
        await cog.make_booking(interaction, when, time, party, name, table, notes)
    except app_commands.AppCommandError as e:
        await cog.cog_app_command_error(interaction, e)
    except (RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
        print(f"[bookings] /book failed: {e}")
        await cog.cog_app_command_error(interaction, app_commands.AppCommandError("Bookings are unavailable right now, try again in a minute."))


async def setup(bot: commands.Bot):
    await bot.add_cog(Bookings(bot))
    bot.tree.add_command(book)
