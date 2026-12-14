"""
Shift announcements. Management only.

/shift schedule <date> <time>   posts a Scheduled Shift with an "I'll be there" button and a live count
/shift start                    posts a Shift Announcement (the shift is on now)
/shift end                      posts Shift Concluded
/shift cancel                   posts Shift Cancelled

Posts go to SHIFT_CHANNEL_ID (or the channel you're in if that isn't set). Start and schedule ping
@everyone. If there's a scheduled shift for today, start,
end and cancel also update that post, and cancel mentions the people who said they were coming.
Saved in shifts_data.json.
"""
import asyncio
import os
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.ext import commands

import dates
import jsonfile
import perms
import settings

CHANNEL_ID = settings.number("SHIFT_CHANNEL_ID")
# where guests book a table, linked in Scheduled Shift posts. Set it to 0 to leave the line out.
RESERVATIONS_CHANNEL_ID = settings.number("RESERVATIONS_CHANNEL_ID", 1581081799965286503)
GAME_LINK = os.getenv("GAME_LINK", "https://www.roblox.com/games/122905746336727/The-Farmers-Oak")
DATA_FILE = "shifts_data.json"
FOOTER = "The Farmers Oak"

COLOUR = discord.Colour(0x355E3B)  # The Farmers Oak green, on every shift post

STATUS = {
    "scheduled": "Scheduled",
    "started": "Happening now",
    "ended": "Finished",
    "cancelled": "Cancelled",
}

lock = asyncio.Lock()


def load():
    return jsonfile.load(DATA_FILE, {"next": 1, "items": {}})


def announcement(guild: discord.Guild | None, title: str, body: str, cc: bool = False) -> discord.Embed:
    top = f"-# {dates.ddmmyyyy(dates.today())}"
    if cc:
        top += "\n**CC:** @everyone"
    e = discord.Embed(title=title, description=f"{top}\n\n{body}", colour=COLOUR)
    icon = guild.icon.url if guild and guild.icon else None
    e.set_author(name="The Farmers Oak", icon_url=icon)
    e.set_footer(text=FOOTER)
    return e


def game_link_line() -> str:
    return f"**Game Link:** {GAME_LINK}"


def reservation_line() -> str:
    if not RESERVATIONS_CHANNEL_ID:
        return ""
    return ("If you would like to make a table reservation for this shift, please do so in "
            f"<#{RESERVATIONS_CHANNEL_ID}>.\n\n")


def join_button() -> discord.ui.Button:
    return discord.ui.Button(label="Join the game", style=discord.ButtonStyle.link, url=GAME_LINK)


def ping_text(ping: bool) -> tuple[str | None, discord.AllowedMentions]:
    # Discord never pings from inside an embed, so the actual ping goes above it.
    # The embed shows the CC line, matching the old announcements.
    if not ping:
        return None, discord.AllowedMentions.none()
    return "@everyone", discord.AllowedMentions(everyone=True)


# ---------------------------------------------------------------- scheduled shifts
def scheduled_embed(guild, num: int, s: dict) -> discord.Embed:
    when = datetime.fromtimestamp(s["at"], dates.UK)
    stamp = int(s["at"])
    pretty = f"{when.strftime('%A')} {when.day} {when.strftime('%B')} at {when.strftime('%H:%M')} {when.strftime('%Z')}"
    body = (
        f"A shift at The Farmers Oak is scheduled to commence on **{pretty}!**\n"
        f"-# That's <t:{stamp}:R>, or <t:{stamp}:t> where you are.\n\n"
        "We invite all guests to join us for an enjoyable experience. Our staff will be ready to welcome you, "
        "serve refreshments and provide assistance throughout your visit.\n\n"
        f"{game_link_line()}\n\n"
        f"{reservation_line()}"
        "Press **I'll be there** below if you plan on joining the shift so we can get an idea of attendance!\n\n"
        "We look forward to seeing you at The Farmers Oak!"
    )
    e = announcement(guild, "Scheduled Shift", body, cc=s.get("cc", True))
    count = len(s["going"])
    e.add_field(name="Coming", value=f"{count} {'person' if count == 1 else 'people'}")
    e.add_field(name="Status", value=STATUS[s["status"]])
    return e


def scheduled_view(num: int, s: dict) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    going = GoingButton(num)
    going.item.disabled = s["status"] != "scheduled"
    view.add_item(going)
    view.add_item(join_button())
    return view


class GoingButton(discord.ui.DynamicItem[discord.ui.Button], template=r"shift:going:(?P<num>\d+)"):
    """the shift number is in the button's id, so it keeps working after the bot restarts"""

    def __init__(self, num: int):
        super().__init__(discord.ui.Button(label="I'll be there", style=discord.ButtonStyle.success,
                                           custom_id=f"shift:going:{num}"))
        self.num = num

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["num"]))

    async def callback(self, interaction: discord.Interaction):
        async with lock:
            data = load()
            s = data["items"].get(str(self.num))
            if not s or s["status"] != "scheduled":
                await interaction.response.send_message("This shift isn't taking sign ups any more.", ephemeral=True)
                return
            me = interaction.user.id
            coming = me not in s["going"]
            if coming:
                s["going"].append(me)
            else:
                s["going"].remove(me)
            jsonfile.save(DATA_FILE, data)
        await interaction.response.edit_message(embed=scheduled_embed(interaction.guild, self.num, s),
                                                view=scheduled_view(self.num, s))
        await interaction.followup.send(
            "You're down as coming. Press it again if plans change." if coming else "No worries, you're off the list.",
            ephemeral=True)


async def refresh_scheduled(client, guild, num: int, s: dict):
    """redraw a scheduled shift post after its status changes"""
    try:
        channel = client.get_channel(s["channel_id"]) or await client.fetch_channel(s["channel_id"])
        message = await channel.fetch_message(s["message_id"])
        await message.edit(embed=scheduled_embed(guild, num, s), view=scheduled_view(num, s))
    except discord.HTTPException:
        pass  # post was deleted, nothing to update


async def todays_shift(statuses: tuple[str, ...], new_status: str):
    """find today's scheduled shift (if any), move it on to new_status, and return it"""
    async with lock:
        data = load()
        today = dates.today()
        found = sorted(
            ((num, s) for num, s in data["items"].items()
             if s["status"] in statuses and datetime.fromtimestamp(s["at"], dates.UK).date() == today),
            key=lambda kv: kv[1]["at"],
        )
        if not found:
            return None, None
        num, s = found[0]
        s["status"] = new_status
        jsonfile.save(DATA_FILE, data)
        return int(num), s


# ---------------------------------------------------------------- cog
class Shifts(commands.GroupCog, group_name="shift", group_description="Shift announcements (Management)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(GoingButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(GoingButton)

    async def channel_for(self, interaction: discord.Interaction):
        if CHANNEL_ID:
            return self.bot.get_channel(CHANNEL_ID) or await self.bot.fetch_channel(CHANNEL_ID)
        return interaction.channel

    async def send(self, interaction, content, mentions, embed, view=None):
        """post the announcement and tell the person who ran it where it went"""
        channel = await self.channel_for(interaction)
        kwargs = {"embed": embed, "allowed_mentions": mentions}
        if content:
            kwargs["content"] = content
        if view:
            kwargs["view"] = view
        try:
            message = await channel.send(**kwargs)
        except discord.Forbidden:
            await interaction.followup.send(f"I'm not allowed to post in {channel.mention}.", ephemeral=True)
            return None
        await interaction.followup.send(f"Posted: {message.jump_url}", ephemeral=True)
        return message

    @app_commands.command(name="schedule", description="Announce a shift coming up, with a sign up button")
    @app_commands.describe(date="today, tomorrow, 24/12 or 2026-12-24", time="UK time, like 19:00 or 7pm",
                           ping="ping everyone (on by default)")
    @perms.management_only()
    async def schedule(self, interaction: discord.Interaction, date: str, time: str, ping: bool = True):
        day, hm = dates.parse_date(date), dates.parse_time(time)
        if not day:
            await interaction.response.send_message("I couldn't read that date. Try `24/12` or `tomorrow`.", ephemeral=True)
            return
        if not hm:
            await interaction.response.send_message("I couldn't read that time. Try `19:00` or `7pm`.", ephemeral=True)
            return
        at = datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=dates.UK)
        if at <= dates.now():
            await interaction.response.send_message("That time has already gone.", ephemeral=True)
            return
        if at > dates.now() + timedelta(days=60):
            await interaction.response.send_message("You can schedule up to 60 days ahead.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        async with lock:
            data = load()
            num = data["next"]
            data["next"] += 1
            s = {"at": at.timestamp(), "status": "scheduled", "going": [], "cc": ping,
                 "by": interaction.user.id, "channel_id": None, "message_id": None}
            content, mentions = ping_text(ping)
            message = await self.send(interaction, content, mentions,
                                      scheduled_embed(interaction.guild, num, s), scheduled_view(num, s))
            if message is None:
                return
            s["channel_id"], s["message_id"] = message.channel.id, message.id
            data["items"][str(num)] = s
            jsonfile.save(DATA_FILE, data)

    @app_commands.command(name="start", description="Announce that a shift is starting now")
    @app_commands.describe(ping="ping everyone (on by default)")
    @perms.management_only()
    async def start(self, interaction: discord.Interaction, ping: bool = True):
        await interaction.response.defer(ephemeral=True)
        body = (
            "Welcome to The Farmers Oak!\n\n"
            "We are pleased to announce that a shift is now commencing. Feel free to join us for food, drinks "
            "and a pleasant experience at The Farmers Oak.\n\n"
            "Please respect our staff and fellow guests throughout the shift. Our team is here to assist you.\n\n"
            f"{game_link_line()}\n\n"
            "We hope you enjoy your visit!"
        )
        content, mentions = ping_text(ping)
        view = discord.ui.View(timeout=None)
        view.add_item(join_button())
        await self.send(interaction, content, mentions,
                        announcement(interaction.guild, "Shift Announcement", body, cc=ping), view)
        num, s = await todays_shift(("scheduled",), "started")
        if s:
            await refresh_scheduled(self.bot, interaction.guild, num, s)

    @app_commands.command(name="end", description="Announce that the shift has finished")
    @perms.management_only()
    async def end(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        body = (
            "The shift at The Farmers Oak has now concluded.\n\n"
            "Thank you to everyone who joined us today for food, drinks and good company. A special thank you "
            "to our staff for their hard work and dedication throughout the shift.\n\n"
            "Keep an eye on this channel for announcements about our next shift. We look forward to welcoming "
            "you back soon!\n\n"
            "See you next time!"
        )
        await self.send(interaction, None, discord.AllowedMentions.none(),
                        announcement(interaction.guild, "Shift Concluded", body))
        num, s = await todays_shift(("started", "scheduled"), "ended")
        if s:
            await refresh_scheduled(self.bot, interaction.guild, num, s)

    @app_commands.command(name="cancel", description="Announce that today's shift is cancelled")
    @app_commands.describe(reason="optional, added to the announcement")
    @perms.management_only()
    async def cancel(self, interaction: discord.Interaction, reason: str | None = None):
        await interaction.response.defer(ephemeral=True)
        num, s = await todays_shift(("scheduled",), "cancelled")
        body = "Unfortunately, today's shift at The Farmers Oak has been cancelled."
        if reason:
            body += f"\n\n**Reason:** {reason.strip()[:300]}"
        body += (
            "\n\nWe apologise for any inconvenience this may cause and thank you for your understanding.\n\n"
            "Keep an eye on this channel for announcements about our next shift. We look forward to "
            "welcoming you soon!\n\n"
            "Thank you for your continued support."
        )
        # let the people who signed up know, since they were planning on it
        content, mentions = None, discord.AllowedMentions.none()
        if s and s["going"]:
            content = "For everyone who was coming: " + " ".join(f"<@{u}>" for u in s["going"][:50])
            mentions = discord.AllowedMentions(users=True)
        await self.send(interaction, content, mentions,
                        announcement(interaction.guild, "Shift Cancelled", body))
        if s:
            await refresh_scheduled(self.bot, interaction.guild, num, s)


async def setup(bot: commands.Bot):
    await bot.add_cog(Shifts(bot))
