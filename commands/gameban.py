"""
Banning people from the Roblox game, using Roblox's own ban system (the same one as banning
someone from your experience in Creator Hub). Moderators and up.

/gameban ban <username> <reason> [duration] [message] [include_alts]
/gameban unban <username> <reason>
/gameban check <username>

Bans cover every place in the game (ROBLOX_UNIVERSE_ID). Leave the duration blank for a permanent
ban. Every ban and unban is posted in MOD_LOG_CHANNEL_ID.

The API key needs universe.user-restriction:read and universe.user-restriction:write.
"""
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.ext import commands

import perms
import roblox
from dates import format_duration, parse_duration
import settings
import style

LOG_CHANNEL_ID = settings.number("MOD_LOG_CHANNEL_ID")
SECTION = "Moderation"  # the same log channel as /mod warn, /mod ban and the rest
MAX_DURATION = timedelta(days=3650)
DEFAULT_MESSAGE = "You've been banned from The Farmers Oak."


def restriction_url(user_id: int) -> str:
    return f"https://apis.roblox.com/cloud/v2/universes/{roblox.UNIVERSE_ID}/user-restrictions/{user_id}"


def profile_link(user_id: int, name: str) -> str:
    return f"[{name}](https://www.roblox.com/users/{user_id}/profile)"


def parse_roblox_duration(value: str | None) -> timedelta | None:
    """Roblox sends durations like '86400s'"""
    if not value or not value.endswith("s"):
        return None
    try:
        return timedelta(seconds=float(value[:-1]))
    except ValueError:
        return None


@app_commands.guild_only()
class GameBans(commands.GroupCog, group_name="gameban", group_description="Bans from the Roblox game"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_unload(self):
        await roblox.close()

    async def log(self, e: discord.Embed):
        channel = self.bot.get_channel(LOG_CHANNEL_ID) if LOG_CHANNEL_ID else None
        if channel:
            try:
                await channel.send(embed=e)
            except discord.HTTPException as err:
                print(f"[gameban] couldn't post to the mod log: {err}")

    async def look_up(self, interaction: discord.Interaction, username: str) -> tuple[int, str] | None:
        """find the Roblox account, or tell the moderator why not"""
        try:
            found = await roblox.find_user(username)
        except roblox.ERRORS as e:
            await interaction.followup.send(f"Couldn't reach Roblox: {e}", ephemeral=True)
            return None
        if not found:
            await interaction.followup.send(f"There's no Roblox account called `{username}`.", ephemeral=True)
        return found

    @app_commands.command(name="ban", description="Ban someone from the Roblox game")
    @app_commands.describe(
        username="their Roblox username",
        reason="why (kept private, for staff)",
        duration="how long, like 1d, 12h or 2w. Leave blank for permanent",
        message="what they see when they try to join (leave blank for a standard message)",
        include_alts="also ban their alt accounts (on by default)",
    )
    @perms.mod_only()
    async def gameban(self, interaction: discord.Interaction, username: str, reason: str,
                      duration: str | None = None, message: str | None = None, include_alts: bool = True):
        length = None
        if duration and duration.strip().lower() not in ("perm", "permanent", "forever"):
            length = parse_duration(duration)
            if not length:
                await interaction.response.send_message(
                    "I couldn't read that duration. Try `1d`, `12h`, `2w` or `1d12h`, or leave it blank for permanent.",
                    ephemeral=True)
                return
            if length > MAX_DURATION:
                await interaction.response.send_message("That's too long. For anything over 10 years, make it permanent.",
                                                        ephemeral=True)
                return

        await interaction.response.defer(ephemeral=True)
        found = await self.look_up(interaction, username)
        if not found:
            return
        user_id, name = found

        restriction = {
            "active": True,
            "privateReason": f"{reason.strip()} (banned by {interaction.user} on Discord)"[:1000],
            "displayReason": (message or DEFAULT_MESSAGE).strip()[:400],
            "excludeAltAccounts": not include_alts,
        }
        if length:
            restriction["duration"] = f"{int(length.total_seconds())}s"
        try:
            await roblox.request("PATCH", restriction_url(user_id), params={"updateMask": "gameJoinRestriction"},
                                 json={"gameJoinRestriction": restriction})
        except roblox.ERRORS as e:
            await interaction.followup.send(f"The ban didn't go through: {e}", ephemeral=True)
            return

        how_long = format_duration(length) if length else "Permanent"
        e = style.embed(f"Game ban | {name}", colour=style.RED, section=SECTION, log=True)
        e.add_field(name="Player", value=profile_link(user_id, name))
        e.add_field(name="Moderator", value=interaction.user.mention)
        e.add_field(name="Length", value=how_long)
        e.add_field(name="Reason", value=reason.strip()[:1024], inline=False)
        e.add_field(name="They see", value=restriction["displayReason"], inline=False)
        e.add_field(name="Alt accounts", value="Banned too" if include_alts else "Not included", inline=False)
        await self.log(e)
        await interaction.followup.send(f"**{name}** is banned from the game ({how_long.lower()}).", ephemeral=True)

    @app_commands.command(name="unban", description="Lift someone's ban from the Roblox game")
    @app_commands.describe(username="their Roblox username", reason="why the ban is being lifted")
    @perms.mod_only()
    async def gameunban(self, interaction: discord.Interaction, username: str, reason: str):
        await interaction.response.defer(ephemeral=True)
        found = await self.look_up(interaction, username)
        if not found:
            return
        user_id, name = found
        try:
            current = await roblox.request("GET", restriction_url(user_id), missing_ok=True)
            if not (current or {}).get("gameJoinRestriction", {}).get("active"):
                await interaction.followup.send(f"**{name}** isn't banned from the game.", ephemeral=True)
                return
            await roblox.request("PATCH", restriction_url(user_id), params={"updateMask": "gameJoinRestriction"},
                                 json={"gameJoinRestriction": {"active": False}})
        except roblox.ERRORS as e:
            await interaction.followup.send(f"The unban didn't go through: {e}", ephemeral=True)
            return

        e = style.embed(f"Game unban | {name}", colour=style.SUCCESS, section=SECTION, log=True)
        e.add_field(name="Player", value=profile_link(user_id, name))
        e.add_field(name="Moderator", value=interaction.user.mention)
        e.add_field(name="Reason", value=reason.strip()[:1024], inline=False)
        await self.log(e)
        await interaction.followup.send(f"**{name}** can join the game again.", ephemeral=True)

    @app_commands.command(name="check", description="Check whether someone is banned from the Roblox game")
    @app_commands.describe(username="their Roblox username")
    @perms.mod_only()
    async def gamebancheck(self, interaction: discord.Interaction, username: str):
        await interaction.response.defer(ephemeral=True)
        found = await self.look_up(interaction, username)
        if not found:
            return
        user_id, name = found
        try:
            current = await roblox.request("GET", restriction_url(user_id), missing_ok=True)
        except roblox.ERRORS as e:
            await interaction.followup.send(f"Couldn't check: {e}", ephemeral=True)
            return

        ban = (current or {}).get("gameJoinRestriction") or {}
        e = style.embed(f"Game ban check | {name}", section=SECTION)
        e.add_field(name="Player", value=profile_link(user_id, name))
        if not ban.get("active"):
            e.description = "Not banned from the game."
        else:
            length = parse_roblox_duration(ban.get("duration"))
            e.colour = style.RED
            e.add_field(name="Banned", value="Yes")
            started = ban.get("startTime")
            if started:
                start = datetime.fromisoformat(started.replace("Z", "+00:00"))
                e.add_field(name="Since", value=discord.utils.format_dt(start, "f"))
                if length:
                    e.add_field(name="Ends", value=discord.utils.format_dt(start + length, "R"))
            e.add_field(name="Length", value=format_duration(length) if length else "Permanent")
            e.add_field(name="Staff reason", value=(ban.get("privateReason") or "None")[:1024], inline=False)
            e.add_field(name="They see", value=(ban.get("displayReason") or "None")[:1024], inline=False)
        await interaction.followup.send(embed=e, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(GameBans(bot))
