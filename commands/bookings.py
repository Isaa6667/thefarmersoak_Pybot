"""
Table bookings for The Farmers Oak, shared with the in-game booking laptop on the front podium.

The game saves every booking as its own Roblox data store entry (data store FarmersOakBookings_v1,
key 2026-12-11_1930_T04_ab12cd). This cog reads and writes those same entries through Roblox Open Cloud,
so a booking made here shows up on the laptop straight away, and a booking made on the laptop is posted
in the bookings channel within a minute.

Booking panel
  /bookings panel            staff: posts the booking panel (embed + buttons) in the channel
    [Make a booking]         opens a form (date, time, guests, name, notes) and picks a free table
    [My bookings]            your upcoming bookings, with a menu to cancel one
    [Cancel a booking]       same list, straight to cancelling
  After booking, the guest gets a DM with the details and a Cancel button (works in DMs, even after
  the bot restarts), and a reminder DM about an hour before. If staff cancel it (here or in game),
  the guest gets a DM too.

Commands
  /book                      anyone: book a table (picks a free table if you don't choose one)
  /bookings mine             your upcoming bookings (with cancel menu)
  /bookings list [date]      staff: everything booked on a day
  /bookings free date time   staff: which tables are free at that time
  /bookings cancel code      staff, or the person who booked it on Discord

.env
  ROBLOX_API_KEY          Open Cloud key (see README.md for the permissions it needs)
  ROBLOX_UNIVERSE_ID      10774935156
  BOOKINGS_CHANNEL_ID     channel where new / cancelled bookings are posted for staff
  PUBLIC_BOOKINGS         "true" (default) lets everyone book, "false" = staff only
  BOOKING_REMINDER_MINUTES  minutes before a booking to DM a reminder (default 60, 0 = off)
"""

import asyncio
import json
import os
import re
import secrets
import traceback
from datetime import date as Date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo
import settings

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

import jsonfile
import perms

# ------------------------------------------------------------------ settings (keep in step with BookingConfig in the game)
API_KEY = os.getenv("ROBLOX_API_KEY", "")
UNIVERSE_ID = os.getenv("ROBLOX_UNIVERSE_ID", "10774935156")
DATASTORE = os.getenv("BOOKINGS_DATASTORE", "FarmersOakBookings_v1")
TOPIC = "FarmersOakBookings"
BOOKINGS_CHANNEL_ID = settings.number("BOOKINGS_CHANNEL_ID")
PUBLIC_BOOKINGS = os.getenv("PUBLIC_BOOKINGS", "true").lower() == "true"
REMINDER_MINUTES = settings.number("BOOKING_REMINDER_MINUTES", 60)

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
AMBER = discord.Colour(0xD69628)
FOOTER = "The Farmers Oak"
SEEN_FILE = "bookings_seen.json"
KEY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})_T(\d+)_(\w+)$")
STATUS = {"booked": "Booked", "seated": "Seated", "done": "Finished", "noshow": "No-show"}

BASE = f"https://apis.roblox.com/cloud/v2/universes/{UNIVERSE_ID}"
ENTRIES = f"{BASE}/data-stores/{quote(DATASTORE, safe='')}/entries"


class BookingError(Exception):
    """a problem to show the user as-is"""


# ------------------------------------------------------------------ helpers
def to_minutes(hhmm: str):
    m = re.match(r"^(\d{1,2})[:.]?(\d{2})$", (hhmm or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def parse_time(text: str):
    """19:30, 1930, 7:30pm, 7pm"""
    t = (text or "").strip().lower().replace(" ", "")
    m = re.match(r"^(\d{1,2})(?::|\.)?(\d{2})?(am|pm)?$", t)
    if not m:
        return None
    h, mi, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if not ampm and m.group(2) is None and h < 11:  # "7" on its own means 7pm
        h += 12
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def from_minutes(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}"


def uk_now() -> datetime:
    return datetime.now(UK)


def uk_today() -> Date:
    return uk_now().date()


def parse_date(text: str):
    """today / tomorrow / 2026-12-24 / 24/12 / 24/12/2026"""
    t = (text or "").strip().lower()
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


def short_date(day: str) -> str:
    d = Date.fromisoformat(day)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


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


def booking_line(b) -> str:
    who = b.get("name", "?")
    src = ", via Discord" if b.get("source") == "discord" else ""
    notes = f" ({b['notes']})" if b.get("notes") else ""
    status = STATUS.get(b.get("status"), "Booked")
    return f"`{b['time']}` **T{b['table']}** {who} ({b.get('party', '?')}), {status}{src}, `{b['code']}`{notes}"


def months_ahead() -> list[str]:
    today = uk_today()
    months, d = [], today.replace(day=1)
    end = today + timedelta(days=DAYS_AHEAD)
    while d <= end:
        months.append(d.strftime("%Y-%m-"))
        d = (d + timedelta(days=32)).replace(day=1)
    return months


def booking_embed(title: str, b: dict, colour=GREEN, description: str | None = None) -> discord.Embed:
    e = discord.Embed(title=title, colour=colour, description=description)
    e.add_field(name="Name", value=b.get("name", "?"))
    e.add_field(name="When", value=f"{pretty_date(b['date'])} at {b['time']}")
    e.add_field(name="Table", value=f"Table {b['table']}, {b.get('party', '?')} guests")
    if b.get("notes"):
        e.add_field(name="Notes", value=b["notes"], inline=False)
    where = f"Discord ({b.get('discordUser', '?')})" if b.get("source") == "discord" else f"In game by {b.get('by', '?')}"
    e.add_field(name="Booked", value=where)
    e.add_field(name="Code", value=f"`{b['code']}`")
    e.set_footer(text=FOOTER)
    return e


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
        if not data or data.get("state") == "DELETED":  # Roblox keeps deleted entries for 30 days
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
        if not info:
            return None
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

    async def upcoming_keys(self) -> list[str]:
        today = uk_today().isoformat()
        keys = []
        for prefix in months_ahead():
            keys += [k for k in await self.list_keys(prefix) if (parse_key(k) or {}).get("date", "") >= today]
        return keys

    async def find_code(self, code: str):
        """find an upcoming booking by its 6 letter code"""
        code = code.strip().lower()
        for key in await self.upcoming_keys():
            if parse_key(key)["code"] == code:
                return key
        return None

    async def publish(self, day: str):
        """tell live game servers to refresh that day (the laptop updates straight away)"""
        try:
            await self.request("POST", f"{BASE}:publishMessage", json={"topic": TOPIC, "message": day})
        except RobloxError as e:
            print(f"[bookings] publish failed: {e}")


# ------------------------------------------------------------------ UI: booking form, my bookings, DM cancel button
def get_cog(client) -> "Bookings":
    return client.get_cog("Bookings")


async def say(interaction: discord.Interaction, text: str = None, **kw):
    """reply or follow up, private where Discord allows it"""
    kw.setdefault("ephemeral", True)
    if interaction.response.is_done():
        await interaction.followup.send(text, **kw)
    else:
        await interaction.response.send_message(text, **kw)


class BookingForm(discord.ui.Modal, title="Book a table"):
    when = discord.ui.TextInput(label="Date", placeholder="today, tomorrow, 24/12 ...", max_length=20)
    time = discord.ui.TextInput(label=f"Time ({OPEN_TIME} to {LAST_BOOKING})", placeholder="19:30", max_length=8)
    party = discord.ui.TextInput(label="Number of guests", placeholder="2", max_length=2)
    name = discord.ui.TextInput(label="Name / Roblox username", max_length=40)
    notes = discord.ui.TextInput(label="Anything we should know? (optional)", style=discord.TextStyle.paragraph,
                                 required=False, max_length=120, placeholder="Birthday, high chair, allergies...")

    def __init__(self, user: discord.abc.User):
        super().__init__()
        self.name.default = getattr(user, "display_name", None) or user.name

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not self.party.value.strip().isdigit():
            await say(interaction, "Number of guests has to be a number, like `4`.")
            return
        await get_cog(interaction.client).book_and_reply(
            interaction, self.when.value, self.time.value, int(self.party.value), self.name.value, None, self.notes.value)


class CancelButton(discord.ui.DynamicItem[discord.ui.Button], template=r"fo-booking:cancel:(?P<code>[0-9a-f]{6})"):
    """the Cancel button on a booking DM. Its custom_id holds the booking code, so it keeps working after restarts."""

    def __init__(self, code: str):
        super().__init__(discord.ui.Button(label="Cancel booking", style=discord.ButtonStyle.danger,
                                           custom_id=f"fo-booking:cancel:{code}"))
        self.code = code

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["code"])

    async def callback(self, interaction: discord.Interaction):
        view = ConfirmView(self.code)
        await interaction.response.send_message("Are you sure you want to cancel this booking?", view=view, ephemeral=True)


class ConfirmView(discord.ui.View):
    def __init__(self, code: str):
        super().__init__(timeout=120)
        self.code = code

    @discord.ui.button(label="Yes, cancel it", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        try:
            b = await get_cog(interaction.client).cancel_booking(interaction.user, self.code)
        except (BookingError, RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
            await say(interaction, str(e))
            return
        self.stop()
        await interaction.edit_original_response(
            content=f"Done, your booking for {pretty_date(b['date'])} at {b['time']} is cancelled.", view=None)

    @discord.ui.button(label="Keep it", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="No problem, your booking is still on.", view=None)


def booking_dm_view(code: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(CancelButton(code))
    return v


class MyBookingsView(discord.ui.View):
    """your upcoming bookings with a menu to cancel one"""

    def __init__(self, bookings: list[dict]):
        super().__init__(timeout=300)
        self.bookings = {b["code"]: b for b in bookings}
        options = [
            discord.SelectOption(
                label=f"{short_date(b['date'])} at {b['time']}, table {b['table']}"[:100],
                description=f"{b.get('name', '?')}, {b.get('party', '?')} guests"[:100],
                value=b["code"],
            )
            for b in bookings[:25]
        ]
        self.pick = discord.ui.Select(placeholder="Pick a booking to cancel...", options=options)
        self.pick.callback = self.on_pick
        self.add_item(self.pick)

    async def on_pick(self, interaction: discord.Interaction):
        code = self.pick.values[0]
        b = self.bookings.get(code)
        text = f"Cancel your booking for **{pretty_date(b['date'])} at {b['time']}** (table {b['table']})?" if b else "Cancel this booking?"
        await interaction.response.send_message(text, view=ConfirmView(code), ephemeral=True)


def my_bookings_embed(bookings: list[dict]) -> discord.Embed:
    e = discord.Embed(title="Your bookings", colour=GREEN)
    if not bookings:
        e.description = "You have no upcoming bookings. Press **Make a booking** to book a table."
    else:
        e.description = "\n".join(
            f"**{pretty_date(b['date'])}** at **{b['time']}**, table {b['table']} for {b.get('party', '?')}"
            f" under {b.get('name', '?')} (`{b['code']}`)"
            for b in bookings
        )[:4000]
    e.set_footer(text=FOOTER)
    return e


class PanelView(discord.ui.View):
    """the buttons under the booking panel. Fixed custom_ids so they keep working after restarts."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Make a booking", style=discord.ButtonStyle.success, custom_id="fo-booking:panel:book")
    async def book(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not PUBLIC_BOOKINGS and not perms.is_staff(interaction.user):
            await say(interaction, "Bookings are made by staff. Ask a member of staff to book for you.")
            return
        await interaction.response.send_modal(BookingForm(interaction.user))

    @discord.ui.button(label="My bookings", style=discord.ButtonStyle.primary, custom_id="fo-booking:panel:mine")
    async def mine(self, interaction: discord.Interaction, button: discord.ui.Button):
        await get_cog(interaction.client).show_mine(interaction)

    @discord.ui.button(label="Cancel a booking", style=discord.ButtonStyle.danger, custom_id="fo-booking:panel:cancel")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await get_cog(interaction.client).show_mine(interaction, cancelling=True)


def panel_embed() -> discord.Embed:
    e = discord.Embed(
        title="Book a table at The Farmers Oak",
        colour=GREEN,
        description=(
            "Coming in with friends? Book a table here and it'll be held for you in game.\n\n"
            "**Make a booking** - pick a day, a time and how many of you there are, and we'll find a table.\n"
            "**My bookings** - see what you've got booked.\n"
            "**Cancel a booking** - plans changed? Cancel here, or from the DM we send you.\n\n"
            f"We take bookings from **{OPEN_TIME}** to **{LAST_BOOKING}** UK time, up to {DAYS_AHEAD} days ahead, "
            f"for up to {MAX_PARTY} people.\n"
            "We'll DM you your booking and a reminder before it, so keep your DMs open for this server."
        ),
    )
    e.set_footer(text=FOOTER)
    return e


# ------------------------------------------------------------------ cog
class Bookings(commands.GroupCog, group_name="bookings", group_description="Table bookings (synced with the game)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = BookingStore()
        self.seen: dict[str, dict] | None = None
        self.lock = asyncio.Lock()

    async def cog_load(self):
        self.bot.add_view(PanelView())
        self.bot.add_dynamic_items(CancelButton)
        self.watch.start()

    async def cog_unload(self):
        self.watch.cancel()
        self.bot.remove_dynamic_items(CancelButton)
        if self.store.session:
            await self.store.session.close()

    # ---------------------------------------------------------- posting
    async def post(self, embed: discord.Embed):
        """post to the staff bookings channel"""
        if not BOOKINGS_CHANNEL_ID:
            return
        channel = self.bot.get_channel(BOOKINGS_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(BOOKINGS_CHANNEL_ID)
            except discord.HTTPException:
                return
        try:
            await channel.send(embed=embed)
        except discord.HTTPException as e:
            print(f"[bookings] couldn't post to the bookings channel: {e}")

    async def dm(self, user_id, embed: discord.Embed, view: discord.ui.View | None = None) -> bool:
        """DM someone. Returns False if their DMs are closed."""
        try:
            user = self.bot.get_user(int(user_id)) or await self.bot.fetch_user(int(user_id))
            await user.send(embed=embed, view=view) if view else await user.send(embed=embed)
            return True
        except (discord.HTTPException, ValueError, TypeError):
            return False

    # ---------------------------------------------------------- core actions
    async def create_booking(self, user: discord.abc.User, when: str, time: str, party: int, name: str,
                             table: int | None, notes: str | None) -> dict:
        d = parse_date(when)
        today = uk_today()
        if not d:
            raise BookingError("I couldn't read that date. Try `today`, `tomorrow`, `24/12` or `2026-12-24`.")
        if d < today:
            raise BookingError("That date is in the past.")
        if d > today + timedelta(days=DAYS_AHEAD):
            raise BookingError(f"You can book up to {DAYS_AHEAD} days ahead.")
        mins = parse_time(time)
        if mins is None:
            raise BookingError("Give the time like `19:30` or `7:30pm`.")
        mins = (mins + 4) // 5 * 5
        if not to_minutes(OPEN_TIME) <= mins <= to_minutes(LAST_BOOKING):
            raise BookingError(f"Bookings are between {OPEN_TIME} and {LAST_BOOKING}.")
        now = uk_now()
        if d == today and mins < now.hour * 60 + now.minute:
            raise BookingError("That time has already passed today.")
        if not 1 <= party <= MAX_PARTY:
            raise BookingError(f"Number of guests must be 1 to {MAX_PARTY}.")
        name = clean(name, 40)
        if not name:
            raise BookingError("Give a name for the booking.")
        notes = clean(notes or "", 120)
        day, hhmm = d.isoformat(), from_minutes(mins)

        async with self.lock:
            bookings = await self.store.day(day)
            if table is not None:
                if table not in TABLES:
                    raise BookingError(f"There's no table {table}. Tables: {', '.join(map(str, TABLES))}.")
                clash = clashes(bookings, hhmm, table)
                if clash:
                    raise BookingError(f"Table {table} is already booked at {clash['time']}. Leave the table blank and I'll find one.")
            else:
                # smallest free table that fits the party
                free = [t for t, seats in sorted(TABLES.items(), key=lambda x: (x[1], x[0]))
                        if seats >= party and not clashes(bookings, hhmm, t)]
                if not free:
                    raise BookingError(f"Sorry, there's no free table for {party} at {hhmm} on {pretty_date(day)}. Try another time.")
                table = free[0]

            code = secrets.token_hex(3)
            key = make_key(day, hhmm, table, code)
            value = {
                "name": name, "party": party, "notes": notes, "status": "booked",
                "source": "discord", "by": f"discord:{user.name}",
                "discordUser": getattr(user, "display_name", user.name), "discordId": str(user.id),
                "created": int(datetime.now().timestamp()), "date": day, "time": hhmm, "table": table,
            }
            await self.store.put(key, value)
            if self.seen is not None:
                self.seen[key] = {"name": name, "source": "discord", "discordId": str(user.id)}
                self.save_seen()
        await self.store.publish(day)
        return {**value, "id": key, "code": code}

    async def cancel_booking(self, user: discord.abc.User, code: str) -> dict:
        key = await self.store.find_code(code)
        if not key:
            raise BookingError("I couldn't find an upcoming booking with that code. It may already be cancelled.")
        b = await self.store.get(key)
        if not b:
            raise BookingError("That booking no longer exists.")
        by_staff = perms.is_staff(user) and b.get("discordId") != str(user.id)
        if not by_staff and b.get("discordId") != str(user.id):
            raise BookingError("You can only cancel bookings you made.")
        async with self.lock:
            await self.store.delete(key)
            if self.seen is not None:
                self.seen.pop(key, None)
                self.save_seen()
        await self.store.publish(b["date"])
        who = getattr(user, "display_name", user.name)
        await self.post(discord.Embed(
            title="Booking cancelled",
            description=f"{b.get('name')}, {pretty_date(b['date'])} at {b['time']}, table {b['table']}. Cancelled by {who}.",
            colour=RED,
        ))
        if by_staff and b.get("discordId"):
            await self.dm(b["discordId"], booking_embed("Your booking was cancelled", b, RED,
                                                        "Sorry, the pub had to cancel this booking. Feel free to book another time."))
        return b

    async def my_upcoming(self, user_id: int) -> list[dict]:
        keys = await self.store.upcoming_keys()
        values = await asyncio.gather(*(self.store.get(k) for k in keys))
        mine = [b for b in values if b and b.get("discordId") == str(user_id)]
        mine.sort(key=lambda b: (b["date"], b["time"]))
        return mine

    # ---------------------------------------------------------- shared replies
    async def book_and_reply(self, interaction: discord.Interaction, when, time, party, name, table, notes):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            b = await self.create_booking(interaction.user, when, time, party, name, table, notes)
        except BookingError as e:
            await say(interaction, str(e))
            return
        except (RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
            print(f"[bookings] booking failed: {e}")
            await say(interaction, "Bookings are down right now, give it a minute and try again.")
            return
        sent = await self.dm(interaction.user.id,
                             booking_embed("You're booked in", b, description="See you at The Farmers Oak. "
                                           "If you can't make it, press the button below to cancel."),
                             booking_dm_view(b["code"]))
        extra = "I've sent the details to your DMs." if sent else "Your DMs are closed so I couldn't message you. Hang on to the code in case you need to cancel."
        await say(interaction, extra, embed=booking_embed("Table booked", b), view=booking_dm_view(b["code"]))
        await self.post(booking_embed("New booking from Discord", b))

    async def show_mine(self, interaction: discord.Interaction, cancelling: bool = False):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            mine = await self.my_upcoming(interaction.user.id)
        except (RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
            print(f"[bookings] my bookings failed: {e}")
            await say(interaction, "Bookings are down right now, give it a minute and try again.")
            return
        if cancelling and not mine:
            await say(interaction, "You have no upcoming bookings to cancel.")
            return
        await say(interaction, embed=my_bookings_embed(mine), view=MyBookingsView(mine) if mine else discord.utils.MISSING)

    # ---------------------------------------------------------- watch: in-game changes + reminders
    def load_seen(self):
        try:
            with open(SEEN_FILE) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save_seen(self):
        jsonfile.save(SEEN_FILE, self.seen)  # temp file first, so a crash mid-save can't wipe it

    @tasks.loop(seconds=60)
    async def watch(self):
        if not API_KEY:
            return
        async with self.lock:
            try:
                await self.check_changes()
            except (RobloxError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                print(f"[bookings] watch failed: {e}")
            except Exception as e:  # an error escaping a loop stops it for good, so log it and try again next minute
                print(f"[bookings] watch hit a bug, trying again next minute: {type(e).__name__}: {e}")
                traceback.print_exception(e)

    async def check_changes(self):
        keys = []
        for prefix in months_ahead():
            keys += await self.store.list_keys(prefix)
        today = uk_today().isoformat()
        current = set(keys)
        if self.seen is None:
            self.seen = self.load_seen()
            if self.seen is None:  # first run ever: remember what's there (and who booked it), don't post it all
                values = await asyncio.gather(*(self.store.get(k) for k in current))
                self.seen = {
                    k: ({"name": v.get("name"), "source": v.get("source"), "discordId": v.get("discordId")} if v else {})
                    for k, v in zip(current, values)
                }
                self.save_seen()
                return

        for key in current & set(self.seen):
            self.seen[key].pop("missing", None)  # it's back in the list, so it was never gone

        removed_codes = {(parse_key(k) or {}).get("code") for k in set(self.seen) - current}
        for key in sorted(current - set(self.seen)):
            b = await self.store.get(key)
            if not b:
                continue
            self.seen[key] = {"name": b.get("name"), "source": b.get("source"), "discordId": b.get("discordId")}
            if b.get("source") != "discord" and b["code"] not in removed_codes:  # not just an in-game edit
                await self.post(booking_embed("New booking from in game", b))

        now = uk_now()
        now_m = now.hour * 60 + now.minute
        for key in sorted(set(self.seen) - current):
            info = parse_key(key)
            if not info or info["date"] < today:
                self.seen.pop(key)
                continue  # just dropped off the end because it's in the past
            moved_to = next((k for k in current if (parse_key(k) or {}).get("code") == info["code"]), None)
            if moved_to:  # edited in game (new time / table): carry over what we know
                old = self.seen.pop(key)
                self.seen.setdefault(moved_to, {}).update(
                    {k: v for k, v in old.items() if k not in ("reminded", "missing")})
                continue

            # Roblox's list can come back short now and then, so a booking missing from it isn't
            # proof it was cancelled. Look it up directly, and only believe it's gone after two
            # checks in a row.
            if await self.store.get(key):
                self.seen[key].pop("missing", None)
                continue
            self.seen[key]["missing"] = self.seen[key].get("missing", 0) + 1
            if self.seen[key]["missing"] < 2:
                continue
            old = self.seen.pop(key)
            if info["date"] == today and to_minutes(info["time"]) <= now_m:
                continue  # its time had already come, so the game cleared it rather than cancelled it
            b = {**info, "name": old.get("name", "?"), "source": old.get("source")}
            await self.post(discord.Embed(
                title="Booking cancelled in game",
                description=f"{b['name']}, {pretty_date(b['date'])} at {b['time']}, table {b['table']} (`{b['code']}`)",
                colour=RED,
            ))
            if old.get("discordId"):  # cancelled in game: tell the guest
                await self.dm(old["discordId"], booking_embed("Your booking was cancelled", b, RED,
                                                              "Sorry, the pub had to cancel this booking. Feel free to book another time."))

        # reminders for today's Discord bookings
        if REMINDER_MINUTES > 0:
            now = uk_now()
            now_m = now.hour * 60 + now.minute
            for key, meta in self.seen.items():
                info = parse_key(key)
                if not info or info["date"] != today or not meta.get("discordId") or meta.get("reminded"):
                    continue
                until = to_minutes(info["time"]) - now_m
                if 0 < until <= REMINDER_MINUTES:
                    b = await self.store.get(key)
                    meta["reminded"] = True
                    if b and b.get("status") == "booked":
                        await self.dm(meta["discordId"], booking_embed(
                            "Your table is coming up", b, AMBER,
                            f"Just a reminder, you're booked in at **{b['time']}** today. See you soon."), booking_dm_view(b["code"]))
        self.save_seen()

    @watch.before_loop
    async def before_watch(self):
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------- slash commands
    @app_commands.command(name="panel", description="Post the booking panel (buttons to book, view and cancel)")
    @perms.staff_only()
    async def panel(self, interaction: discord.Interaction):
        await interaction.channel.send(embed=panel_embed(), view=PanelView())
        await say(interaction, "Booking panel posted.")

    @app_commands.command(name="add", description="Book a table (staff can book for anyone)")
    @app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24", time="e.g. 19:30", party="number of guests",
                           name="name / Roblox username for the booking", table="leave blank to pick a free table", notes="optional")
    async def add(self, interaction: discord.Interaction, when: str, time: str, party: int, name: str,
                  table: int | None = None, notes: str | None = None):
        if not PUBLIC_BOOKINGS and not perms.is_staff(interaction.user):
            raise app_commands.CheckFailure("Bookings are made by staff. Ask a member of staff to book for you.")
        await self.book_and_reply(interaction, when, time, party, name, table, notes)

    @app_commands.command(name="mine", description="Your upcoming bookings, with a menu to cancel one")
    async def mine(self, interaction: discord.Interaction):
        await self.show_mine(interaction)

    @app_commands.command(name="list", description="Show every booking on a day")
    @app_commands.describe(when="today (default), tomorrow, 24/12 or 2026-12-24")
    @perms.staff_only()
    async def list_(self, interaction: discord.Interaction, when: str = "today"):
        await interaction.response.defer(ephemeral=True)
        d = parse_date(when)
        if not d:
            raise app_commands.AppCommandError("I couldn't read that date.")
        bookings = await self.store.day(d.isoformat())
        e = discord.Embed(title=f"Bookings for {pretty_date(d.isoformat())}", colour=GREEN)
        if not bookings:
            e.description = "Nothing booked yet."
        else:
            guests = sum(int(b.get("party", 0)) for b in bookings if b.get("status") != "noshow")
            e.description = "\n".join(booking_line(b) for b in bookings)[:4000]
            e.set_footer(text=f"{len(bookings)} bookings, {guests} guests | {FOOTER}")
        await say(interaction, embed=e)

    @app_commands.command(name="free", description="Which tables are free at a time")
    @app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24", time="e.g. 19:30")
    @perms.staff_only()
    async def free(self, interaction: discord.Interaction, when: str, time: str):
        await interaction.response.defer(ephemeral=True)
        d, mins = parse_date(when), parse_time(time)
        if not d or mins is None:
            raise app_commands.AppCommandError("Give a date and a time like `19:30`.")
        bookings = await self.store.day(d.isoformat())
        rows = []
        for t, seats in TABLES.items():
            clash = clashes(bookings, from_minutes(mins), t)
            rows.append(f"T{t} ({seats} seats) - taken, {clash.get('name', '?')} at {clash['time']}" if clash else f"T{t} ({seats} seats) - **free**")
        e = discord.Embed(title=f"Tables at {from_minutes(mins)}, {pretty_date(d.isoformat())}", description="\n".join(rows), colour=GREEN)
        await say(interaction, embed=e)

    @app_commands.command(name="cancel", description="Cancel a booking by its code")
    @app_commands.describe(code="the 6 letter code from the booking message")
    async def cancel(self, interaction: discord.Interaction, code: str):
        await interaction.response.defer(ephemeral=True)
        try:
            b = await self.cancel_booking(interaction.user, code)
        except BookingError as e:
            raise app_commands.AppCommandError(str(e))
        await say(interaction, f"Cancelled: {booking_line(b)}")


# /book: short top-level command. With no options it opens the booking form.
@app_commands.command(name="book", description="Book a table at The Farmers Oak")
@app_commands.describe(when="today, tomorrow, 24/12 or 2026-12-24 (leave everything blank to open the form)",
                       time="e.g. 19:30", party="number of guests", name="your Roblox username",
                       table="leave blank and we'll pick one", notes="anything we should know")
async def book(interaction: discord.Interaction, when: str | None = None, time: str | None = None,
               party: int | None = None, name: str | None = None, table: int | None = None, notes: str | None = None):
    if not PUBLIC_BOOKINGS and not perms.is_staff(interaction.user):
        await say(interaction, "Bookings are made by staff. Ask a member of staff to book for you.")
        return
    if not (when and time and party):
        await interaction.response.send_modal(BookingForm(interaction.user))
        return
    await get_cog(interaction.client).book_and_reply(
        interaction, when, time, party, name or interaction.user.display_name, table, notes)


async def setup(bot: commands.Bot):
    await bot.add_cog(Bookings(bot))
    bot.tree.add_command(book)
