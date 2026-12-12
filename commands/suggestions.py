"""
Suggestions.

/suggest              anyone: opens a form, then posts the idea in SUGGESTIONS_CHANNEL_ID with
                      For / Against buttons and a thread to talk about it
/suggestion review    Management: mark one approved, denied or being looked at. The person who
                      suggested it gets a DM.

Votes are saved in suggestions_data.json. Click the same button again to take your vote back.
"""
import asyncio

import discord
from discord import app_commands
from discord.ext import commands

import jsonfile
import perms
import settings

CHANNEL_ID = settings.number("SUGGESTIONS_CHANNEL_ID")
DATA_FILE = "suggestions_data.json"
FOOTER = "The Farmers Oak | Suggestions"

STATUSES = {
    "open": ("Open for votes", discord.Colour(0x355E3B)),
    "considering": ("Being looked at", discord.Colour(0xD69628)),
    "approved": ("Approved", discord.Colour(0x3B8C4A)),
    "denied": ("Denied", discord.Colour(0xBE3C32)),
}

lock = asyncio.Lock()  # one change to the file at a time


def load():
    return jsonfile.load(DATA_FILE, {"next": 1, "items": {}})


def suggestion_embed(num: int, s: dict) -> discord.Embed:
    label, colour = STATUSES[s["status"]]
    e = discord.Embed(title=f"#{num}  {s['title']}", description=s["details"] or None, colour=colour)
    e.set_author(name=s["author_name"], icon_url=s.get("author_avatar") or None)
    e.add_field(name="Votes", value=f"{len(s['up'])} for, {len(s['down'])} against")
    status = label
    if s.get("note"):
        status += f"\n{s['note']}"
    e.add_field(name="Status", value=status)
    e.set_footer(text=FOOTER)
    return e


def suggestion_view(num: int, s: dict) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    closed = s["status"] in ("approved", "denied")
    for way in ("up", "down"):
        button = VoteButton(num, way)
        button.item.disabled = closed
        view.add_item(button)
    return view


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"suggest:(?P<way>up|down):(?P<num>\d+)"):
    """the number is in the button's id, so votes keep working after the bot restarts"""

    def __init__(self, num: int, way: str):
        label, style = ("For", discord.ButtonStyle.success) if way == "up" else ("Against", discord.ButtonStyle.danger)
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"suggest:{way}:{num}"))
        self.num, self.way = num, way

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["num"]), match["way"])

    async def callback(self, interaction: discord.Interaction):
        async with lock:
            data = load()
            s = data["items"].get(str(self.num))
            if not s:
                await interaction.response.send_message("I can't find that suggestion any more.", ephemeral=True)
                return
            if s["status"] in ("approved", "denied"):
                await interaction.response.send_message("Voting on this one has closed.", ephemeral=True)
                return
            me = interaction.user.id
            mine, other = (s["up"], s["down"]) if self.way == "up" else (s["down"], s["up"])
            if me in mine:
                mine.remove(me)  # clicking again takes the vote back
            else:
                mine.append(me)
                if me in other:
                    other.remove(me)
            jsonfile.save(DATA_FILE, data)
        await interaction.response.edit_message(embed=suggestion_embed(self.num, s), view=suggestion_view(self.num, s))


class SuggestForm(discord.ui.Modal, title="Make a suggestion"):
    idea = discord.ui.TextInput(label="Your idea in a few words", max_length=100,
                                placeholder="Add a Sunday roast to the menu")
    details = discord.ui.TextInput(label="Tell us more (optional)", style=discord.TextStyle.paragraph,
                                   required=False, max_length=1000,
                                   placeholder="Why it'd be good, how it could work...")

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.client.get_channel(CHANNEL_ID)
        if channel is None:
            await interaction.response.send_message(
                "Suggestions aren't set up yet. Let Management know.", ephemeral=True)
            return

        async with lock:
            data = load()
            num = data["next"]
            data["next"] += 1
            user = interaction.user
            s = {
                "title": self.idea.value.strip(),
                "details": self.details.value.strip(),
                "author_id": user.id,
                "author_name": user.display_name,
                "author_avatar": user.display_avatar.url,
                "up": [], "down": [],
                "status": "open", "note": "",
                "channel_id": channel.id, "message_id": None,
            }
            message = await channel.send(embed=suggestion_embed(num, s), view=suggestion_view(num, s))
            s["message_id"] = message.id
            data["items"][str(num)] = s
            jsonfile.save(DATA_FILE, data)

        try:
            await message.create_thread(name=f"#{num} {s['title']}"[:100])
        except discord.HTTPException:
            pass  # no thread permission, the suggestion still works
        await interaction.response.send_message(f"Thanks, your suggestion is up: {message.jump_url}", ephemeral=True)


class Suggestions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(VoteButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(VoteButton)

    @app_commands.command(name="suggest", description="Suggest an idea for the pub or the server")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 300, key=lambda i: i.user.id)
    async def suggest(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SuggestForm())

    suggestion = app_commands.Group(name="suggestion", description="Look after suggestions")

    @suggestion.command(name="review", description="Mark a suggestion approved, denied or being looked at")
    @app_commands.describe(number="the number on the suggestion, like 12",
                           decision="what you've decided",
                           note="a short reason, shown on the suggestion and sent to them")
    @app_commands.choices(decision=[
        app_commands.Choice(name="Approved", value="approved"),
        app_commands.Choice(name="Denied", value="denied"),
        app_commands.Choice(name="Being looked at", value="considering"),
        app_commands.Choice(name="Back to open", value="open"),
    ])
    @perms.management_only()
    async def review(self, interaction: discord.Interaction, number: int,
                     decision: app_commands.Choice[str], note: str | None = None):
        async with lock:
            data = load()
            s = data["items"].get(str(number))
            if not s:
                await interaction.response.send_message(f"There's no suggestion #{number}.", ephemeral=True)
                return
            s["status"] = decision.value
            s["note"] = (note or "").strip()[:300]
            s["reviewed_by"] = interaction.user.id
            jsonfile.save(DATA_FILE, data)

        await interaction.response.defer(ephemeral=True)
        try:
            channel = self.bot.get_channel(s["channel_id"]) or await self.bot.fetch_channel(s["channel_id"])
            message = await channel.fetch_message(s["message_id"])
            await message.edit(embed=suggestion_embed(number, s), view=suggestion_view(number, s))
        except discord.HTTPException:
            await interaction.followup.send(
                f"Saved, but I couldn't update the message for #{number}. It may have been deleted.", ephemeral=True)
            return

        told = ""
        if decision.value != "open":
            try:
                author = self.bot.get_user(s["author_id"]) or await self.bot.fetch_user(s["author_id"])
                text = f"Your suggestion **{s['title']}** has been marked **{STATUSES[decision.value][0].lower()}**."
                if s["note"]:
                    text += f"\n\n{s['note']}"
                await author.send(text + f"\n\n{message.jump_url}")
                told = " and let them know"
            except discord.HTTPException:
                told = ", but their DMs are closed so they weren't told"
        await interaction.followup.send(f"Marked #{number} as {decision.name.lower()}{told}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Suggestions(bot))
