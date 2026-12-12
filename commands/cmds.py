import discord
from discord import app_commands
from discord.ext import commands

EMBED_COLOUR = discord.Colour(0x355E3B)
FOOTER = "The Farmers Oak"

# The sections shown in the /cmds dropdown, in order.
# key: (label, what it covers)
CATEGORIES = {
    "bookings": ("Bookings", "Booking tables and looking after reservations."),
    "staff": ("Staff", "Shift announcements, leave of absence, staff documents and activity from the game."),
    "training": ("Training", "The staff quiz, the manual and training cohorts."),
    "hr": ("HR", "Promotions, demotions, infractions and staff profiles."),
    "moderation": ("Moderation", "Warnings, timeouts, kicks, bans, game bans and case logs."),
    "general": ("General", "Suggestions, bot status and this list."),
}

# Which section a command lands in. Groups and standalone commands go by name,
# plain cog commands (like /warn or /quiz) go by the cog they live in.
# Sections with nothing in them (say, training when it's switched off) are hidden.
BY_NAME = {
    "book": "bookings",
    "bookings": "bookings",
    "shift": "staff",
    "loa": "staff",
    "documents": "staff",
    "activity": "staff",
    "training": "training",
    "cohort": "training",
    "staff": "hr",
    "infraction": "hr",
    "suggest": "general",
    "suggestion": "general",
    "system": "general",
    "cmds": "general",
}
BY_COG = {
    "Moderation": "moderation",
    "GameBans": "moderation",
    "TrainingQuiz": "training",
}


def category_of(cmd) -> str:
    if cmd.name in BY_NAME:
        return BY_NAME[cmd.name]
    cog = getattr(cmd, "binding", None)
    if cog is not None:
        return BY_COG.get(type(cog).__name__, "general")
    return "general"


def usage(cmd: app_commands.Command) -> str:
    """/bookings add <when> <time> [notes]: <> is needed, [] is optional"""
    parts = [f"/{cmd.qualified_name}"]
    for p in cmd.parameters:
        parts.append(f"<{p.display_name}>" if p.required else f"[{p.display_name}]")
    return " ".join(parts)


def sort_commands(bot: commands.Bot) -> dict[str, list[app_commands.Command]]:
    """every slash command, flattened out of its group and sorted into a section"""
    sections = {key: [] for key in CATEGORIES}
    for cmd in bot.tree.get_commands():
        key = category_of(cmd)
        if isinstance(cmd, app_commands.Group):
            subs = cmd.walk_commands()
            sections.setdefault(key, []).extend(c for c in subs if isinstance(c, app_commands.Command))
        else:
            sections.setdefault(key, []).append(cmd)
    for cmds in sections.values():
        cmds.sort(key=lambda c: c.qualified_name)
    return sections


def overview_embed(sections: dict) -> discord.Embed:
    total = sum(len(c) for c in sections.values())
    e = discord.Embed(
        title="The Farmers Oak | Commands",
        description=(
            "Pick a section from the menu below to see what's in it.\n"
            "Some commands only work for staff or Management."
        ),
        colour=EMBED_COLOUR,
    )
    for key, (label, about) in CATEGORIES.items():
        count = len(sections.get(key, []))
        if count:
            e.add_field(name=f"{label} ({count})", value=about, inline=False)
    e.set_footer(text=f"{total} commands | {FOOTER}")
    return e


def section_embed(key: str, cmds: list) -> discord.Embed:
    label, about = CATEGORIES.get(key, (key.title(), ""))
    lines = [f"`{usage(c)}`\n{c.description or 'No description yet.'}" for c in cmds]
    e = discord.Embed(
        title=f"Commands | {label}",
        description=(about + "\n\n" + "\n\n".join(lines))[:4000] if lines else "Nothing here yet.",
        colour=EMBED_COLOUR,
    )
    e.set_footer(text=f"<> needs filling in, [] is optional | {FOOTER}")
    return e


class SectionPicker(discord.ui.Select):
    def __init__(self, sections: dict):
        self.sections = sections
        options = [discord.SelectOption(label="Overview", value="overview", description="Back to the start")]
        for key, (label, about) in CATEGORIES.items():
            if sections.get(key):
                options.append(discord.SelectOption(label=label, value=key, description=about[:100]))
        super().__init__(placeholder="Choose a section...", options=options)

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        for option in self.options:
            option.default = option.value == choice
        embed = overview_embed(self.sections) if choice == "overview" else section_embed(choice, self.sections[choice])
        await interaction.response.edit_message(embed=embed, view=self.view)


class CmdsView(discord.ui.View):
    def __init__(self, author_id: int, sections: dict):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.message: discord.InteractionMessage | None = None
        self.add_item(SectionPicker(sections))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run `/cmds` yourself to get your own menu.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        # grey the menu out once it stops working
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class CmdsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="cmds", description="See everything the bot can do")
    async def cmds(self, interaction: discord.Interaction):
        sections = sort_commands(self.bot)
        if not any(sections.values()):
            await interaction.response.send_message("No commands are loaded right now.", ephemeral=True)
            return
        view = CmdsView(interaction.user.id, sections)
        await interaction.response.send_message(embed=overview_embed(sections), view=view, ephemeral=True)
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(CmdsCog(bot))
