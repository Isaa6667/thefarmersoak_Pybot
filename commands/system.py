import math

import discord
from discord import app_commands
from discord.ext import commands

import perms
import settings
import style

# what each part of the bot needs in config.json or .env. "bot" is always checked.
NEEDS = {
    "bot": ["GUILD_ID", "STAFF_ROLE_ID", "MOD_ROLE_ID", "MANAGEMENT_ROLE_ID", "LANDLORD_ROLE_ID"],
    "moderation": ["MOD_LOG_CHANNEL_ID"],
    "bookings": ["ROBLOX_API_KEY", "BOOKINGS_CHANNEL_ID"],
    "suggestions": ["SUGGESTIONS_CHANNEL_ID"],
    "leave": ["LOA_CHANNEL_ID"],
    "shifts": ["SHIFT_CHANNEL_ID"],
    "hr": ["HR_LOG_CHANNEL_ID"],
    "gameban": ["ROBLOX_API_KEY", "MOD_LOG_CHANNEL_ID"],
    "loyalty": ["ROBLOX_API_KEY"],
    "rolesync": ["ROLE_SYNC_GROUP"],
    "portalsync": ["ROBLOX_API_KEY", "HR_LOG_CHANNEL_ID"],
}


def check_setting(name: str, guild: discord.Guild | None) -> str | None:
    """None if the setting looks right, otherwise what's wrong with it"""
    raw = settings.text(name)
    if not raw:
        return "not set"
    if guild is None or not name.endswith("_ID") or name in ("GUILD_ID", "ROBLOX_UNIVERSE_ID", "ROBLOX_GROUP_ID"):
        return None
    ids = [int(part) for part in raw.replace(" ", "").split(",") if part.isdigit()]
    if not ids:
        return "isn't a Discord ID"
    if name.endswith("_ROLE_ID"):
        missing = [i for i in ids if guild.get_role(i) is None]
        return f"no role with ID {missing[0]} in this server" if missing else None
    missing = [i for i in ids if guild.get_channel(i) is None]
    return f"no channel with ID {missing[0]} in this server" if missing else None


def latency(bot) -> str:
    # discord.py has no latency yet for the first few seconds after connecting
    return "still connecting" if math.isnan(bot.latency) else f"{round(bot.latency * 1000)}ms"


class System(commands.GroupCog, group_name="system", group_description="Check on the bot"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="ping", description="Check the bot is responding")
    async def ping(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"Pong, {latency(self.bot)}.", ephemeral=True)

    @app_commands.command(name="status", description="How the bot is running and whether it's set up right")
    @perms.staff_only()
    async def status(self, interaction: discord.Interaction):
        on = getattr(self.bot, "modules_on", [])
        off = getattr(self.bot, "modules_off", [])
        started = getattr(self.bot, "started", None)

        e = style.embed("Bot status", section="System")
        e.add_field(name="Latency", value=latency(self.bot))
        e.add_field(name="Online since", value=discord.utils.format_dt(started, "R") if started else "Unknown")
        e.add_field(name="Commands", value=str(len(list(self.bot.tree.walk_commands()))))
        e.add_field(name="Running", value=", ".join(on) or "Nothing", inline=False)
        if off:
            e.add_field(name="Switched off", value=", ".join(off), inline=False)

        problems = []
        for module in ["bot", *on]:
            for name in NEEDS.get(module, []):
                issue = check_setting(name, interaction.guild)
                if issue:
                    problems.append(f"`{name}` {issue}")
        for module in on:
            # a part of the bot can add its own warnings by having a problems(bot) function
            check = getattr(self.bot.extensions.get(f"commands.{module}"), "problems", None)
            if check:
                problems += check(self.bot)
        e.add_field(
            name="Settings",
            value="\n".join(dict.fromkeys(problems))[:1024] if problems else "Everything's set up.",
            inline=False,
        )
        if problems:
            e.colour = style.AMBER
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(System(bot))
