import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
MOD_ROLE_ID = 1579980133257711816          # Role allowed to use moderation commands
DATA_FILE = Path("moderation_data.json")    # Warnings + case history
LOG_CHANNEL_ID = int(os.getenv("MOD_LOG_CHANNEL_ID", "1559097878545305641"))  # Mod log channel

EMBED_COLOUR = discord.Colour(0x355E3B)
FOOTER = "The Farmers Oak | Moderation"

ACTION_COLOURS = {
    "Warn": discord.Colour.gold(),
    "Timeout": discord.Colour.orange(),
    "Untimeout": discord.Colour.green(),
    "Kick": discord.Colour.dark_orange(),
    "Ban": discord.Colour.red(),
    "Unban": discord.Colour.green(),
    "Warning Removed": discord.Colour.green(),
    "Warnings Cleared": discord.Colour.green(),
}

MAX_TIMEOUT = timedelta(days=28)  # Discord's limit


# ---------------------------------------------------------------------------
# JSON storage
# ---------------------------------------------------------------------------
def load_data() -> dict:
    if DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text())
            data.setdefault("next_case", 1)
            data.setdefault("warnings", {})
            data.setdefault("cases", [])
            return data
        except (json.JSONDecodeError, OSError):
            pass
    return {"next_case": 1, "warnings": {}, "cases": []}


def save_data(data: dict) -> None:
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(DATA_FILE)


def add_case(guild_id: int, action: str, user: discord.abc.User,
             moderator: discord.abc.User, reason: str, extra: dict | None = None) -> int:
    """Records a case in the history, returns the case number."""
    data = load_data()
    case_id = data["next_case"]
    data["next_case"] += 1
    case = {
        "case": case_id,
        "guild_id": guild_id,
        "action": action,
        "user_id": user.id,
        "user_name": str(user),
        "moderator_id": moderator.id,
        "moderator_name": str(moderator),
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        case.update(extra)
    data["cases"].append(case)

    if action == "Warn":
        key = f"{guild_id}:{user.id}"
        data["warnings"].setdefault(key, []).append({
            "id": case_id,
            "reason": reason,
            "moderator_id": moderator.id,
            "timestamp": case["timestamp"],
        })

    save_data(data)
    return case_id


def get_warnings(guild_id: int, user_id: int) -> list:
    return load_data()["warnings"].get(f"{guild_id}:{user_id}", [])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def parse_duration(text: str) -> timedelta | None:
    """Accepts things like 10m, 2h, 1d, 1w, or combos like 1d12h."""
    matches = re.findall(r"(\d+)\s*([smhdw])", text.lower())
    if not matches or "".join(f"{n}{u}" for n, u in matches) != re.sub(r"\s+", "", text.lower()):
        return None
    units = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
    delta = timedelta()
    for amount, unit in matches:
        delta += timedelta(**{units[unit]: int(amount)})
    return delta if delta.total_seconds() > 0 else None


def format_duration(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        if seconds >= size:
            count, seconds = divmod(seconds, size)
            parts.append(f"{count} {name}{'s' if count != 1 else ''}")
    return ", ".join(parts) or "0 seconds"


def is_moderator():
    async def predicate(interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member):
            raise app_commands.CheckFailure("This command can only be used in a server.")
        if any(role.id == MOD_ROLE_ID for role in interaction.user.roles):
            return True
        raise app_commands.CheckFailure("You need the moderation role to use this command.")
    return app_commands.check(predicate)


def hierarchy_error(interaction: discord.Interaction, target: discord.Member) -> str | None:
    """Returns an error message if the target can't be actioned, otherwise None."""
    guild = interaction.guild
    me = guild.me
    if target.id == interaction.user.id:
        return "You can't use moderation commands on yourself."
    if target.id == me.id:
        return "I can't moderate myself."
    if target.id == guild.owner_id:
        return "You can't moderate the server owner."
    if interaction.user.id != guild.owner_id and target.top_role >= interaction.user.top_role:
        return "You can't moderate someone with an equal or higher role than you."
    if target.top_role >= me.top_role:
        return "That member's role is higher than or equal to mine. Move my role above theirs."
    return None


def dm_embed(action: str, guild: discord.Guild, reason: str,
             moderator: discord.abc.User, case_id: int, extra_fields: dict | None = None) -> discord.Embed:
    past = {
        "Warn": "warned", "Timeout": "timed out", "Kick": "kicked", "Ban": "banned",
        "Untimeout": "removed from timeout", "Unban": "unbanned",
        "Warning Removed": "had a warning removed",
    }.get(action, action.lower())
    embed = discord.Embed(
        title=f"You have been {past}",
        description=f"You have been **{past}** in **{guild.name}**.",
        colour=ACTION_COLOURS.get(action, EMBED_COLOUR),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Reason", value=reason, inline=False)
    for name, value in (extra_fields or {}).items():
        embed.add_field(name=name, value=value, inline=True)
    embed.add_field(name="Moderator", value=str(moderator), inline=True)
    embed.add_field(name="Case", value=f"#{case_id}", inline=True)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=FOOTER)
    return embed


def action_embed(action: str, user: discord.abc.User, moderator: discord.abc.User,
                 reason: str, case_id: int, dm_sent: bool | None,
                 extra_fields: dict | None = None) -> discord.Embed:
    embed = discord.Embed(
        title=f"{action} | Case #{case_id}",
        colour=ACTION_COLOURS.get(action, EMBED_COLOUR),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="User", value=f"{user.mention} (`{user.id}`)", inline=True)
    embed.add_field(name="Moderator", value=moderator.mention, inline=True)
    for name, value in (extra_fields or {}).items():
        embed.add_field(name=name, value=value, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    if dm_sent is not None:
        embed.add_field(
            name="DM",
            value="✅ User was notified" if dm_sent else "❌ Couldn't DM user (DMs closed)",
            inline=False,
        )
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.set_footer(text=FOOTER)
    return embed


async def try_dm(user: discord.abc.User, embed: discord.Embed) -> bool:
    try:
        await user.send(embed=embed)
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------
class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def log(self, guild: discord.Guild, embed: discord.Embed) -> None:
        if not LOG_CHANNEL_ID:
            return
        channel = guild.get_channel(LOG_CHANNEL_ID)
        if channel is not None:
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                pass

    async def finish(self, interaction: discord.Interaction, embed: discord.Embed) -> None:
        await interaction.followup.send(embed=embed)
        await self.log(interaction.guild, embed)

    # ---------------- Warn ----------------
    @app_commands.command(name="warn", description="Warn a member and DM them")
    @app_commands.describe(member="Member to warn", reason="Reason for the warning")
    @app_commands.guild_only()
    @is_moderator()
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if err := hierarchy_error(interaction, member):
            return await interaction.response.send_message(err, ephemeral=True)
        await interaction.response.defer()

        case_id = add_case(interaction.guild.id, "Warn", member, interaction.user, reason)
        total = len(get_warnings(interaction.guild.id, member.id))
        extra = {"Total Warnings": str(total)}

        dm_sent = await try_dm(member, dm_embed("Warn", interaction.guild, reason, interaction.user, case_id, extra))
        await self.finish(interaction, action_embed("Warn", member, interaction.user, reason, case_id, dm_sent, extra))

    # ---------------- Warnings ----------------
    @app_commands.command(name="warnings", description="View a member's warnings")
    @app_commands.describe(member="Member to check")
    @app_commands.guild_only()
    @is_moderator()
    async def warnings(self, interaction: discord.Interaction, member: discord.User):
        warns = get_warnings(interaction.guild.id, member.id)
        embed = discord.Embed(
            title=f"Warnings for {member}",
            colour=EMBED_COLOUR,
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=FOOTER)

        if not warns:
            embed.description = "✅ This user has no warnings."
        else:
            embed.description = f"**Total:** {len(warns)}"
            for w in warns[-25:]:  # embed field limit
                ts = int(datetime.fromisoformat(w["timestamp"]).timestamp())
                embed.add_field(
                    name=f"ID #{w['id']}",
                    value=f"**Reason:** {w['reason'][:900]}\n**By:** <@{w['moderator_id']}>\n**When:** <t:{ts}:R>",
                    inline=False,
                )
            if len(warns) > 25:
                embed.set_footer(text=f"{FOOTER} | Showing latest 25 of {len(warns)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ---------------- Remove warning ----------------
    @app_commands.command(name="removewarning", description="Remove a single warning by its ID")
    @app_commands.describe(member="Member the warning belongs to", warning_id="Warning ID (shown in /warnings)",
                           reason="Why it's being removed")
    @app_commands.guild_only()
    @is_moderator()
    async def removewarning(self, interaction: discord.Interaction, member: discord.User,
                            warning_id: int, reason: str = "No reason provided"):
        data = load_data()
        key = f"{interaction.guild.id}:{member.id}"
        warns = data["warnings"].get(key, [])
        match = next((w for w in warns if w["id"] == warning_id), None)
        if match is None:
            return await interaction.response.send_message(
                f"No warning with ID #{warning_id} found for {member.mention}.", ephemeral=True)

        warns.remove(match)
        if warns:
            data["warnings"][key] = warns
        else:
            data["warnings"].pop(key, None)
        save_data(data)
        await interaction.response.defer()

        case_id = add_case(interaction.guild.id, "Warning Removed", member, interaction.user, reason,
                           {"removed_warning_id": warning_id})
        extra = {"Removed Warning": f"#{warning_id}", "Remaining": str(len(warns))}
        dm_sent = await try_dm(member, dm_embed("Warning Removed", interaction.guild, reason,
                                                interaction.user, case_id, extra))
        await self.finish(interaction, action_embed("Warning Removed", member, interaction.user,
                                                    reason, case_id, dm_sent, extra))

    # ---------------- Clear warnings ----------------
    @app_commands.command(name="clearwarnings", description="Remove all warnings from a member")
    @app_commands.describe(member="Member to clear", reason="Why they're being cleared")
    @app_commands.guild_only()
    @is_moderator()
    async def clearwarnings(self, interaction: discord.Interaction, member: discord.User,
                            reason: str = "No reason provided"):
        data = load_data()
        removed = data["warnings"].pop(f"{interaction.guild.id}:{member.id}", [])
        if not removed:
            return await interaction.response.send_message(f"{member.mention} has no warnings.", ephemeral=True)
        save_data(data)
        await interaction.response.defer()

        case_id = add_case(interaction.guild.id, "Warnings Cleared", member, interaction.user, reason,
                           {"cleared_count": len(removed)})
        await self.finish(interaction, action_embed("Warnings Cleared", member, interaction.user, reason,
                                                    case_id, None, {"Cleared": str(len(removed))}))

    # ---------------- Timeout ----------------
    @app_commands.command(name="timeout", description="Timeout (mute) a member")
    @app_commands.describe(member="Member to timeout", duration="e.g. 10m, 2h, 1d, 1d12h (max 28d)",
                           reason="Reason for the timeout")
    @app_commands.guild_only()
    @is_moderator()
    async def timeout(self, interaction: discord.Interaction, member: discord.Member,
                      duration: str, reason: str = "No reason provided"):
        if err := hierarchy_error(interaction, member):
            return await interaction.response.send_message(err, ephemeral=True)
        delta = parse_duration(duration)
        if delta is None:
            return await interaction.response.send_message(
                "Invalid duration. Use formats like `10m`, `2h`, `1d`, `1d12h`.", ephemeral=True)
        if delta > MAX_TIMEOUT:
            return await interaction.response.send_message("Timeouts can't be longer than 28 days.", ephemeral=True)
        await interaction.response.defer()

        try:
            await member.timeout(delta, reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            return await interaction.followup.send("I don't have permission to timeout that member "
                                                   "(I need **Moderate Members**).", ephemeral=True)

        ends = int((datetime.now(timezone.utc) + delta).timestamp())
        case_id = add_case(interaction.guild.id, "Timeout", member, interaction.user, reason,
                           {"duration_seconds": int(delta.total_seconds())})
        extra = {"Duration": format_duration(delta), "Ends": f"<t:{ends}:R>"}
        dm_sent = await try_dm(member, dm_embed("Timeout", interaction.guild, reason, interaction.user, case_id, extra))
        await self.finish(interaction, action_embed("Timeout", member, interaction.user, reason, case_id, dm_sent, extra))

    # ---------------- Untimeout ----------------
    @app_commands.command(name="untimeout", description="Remove a member's timeout")
    @app_commands.describe(member="Member to untimeout", reason="Reason")
    @app_commands.guild_only()
    @is_moderator()
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member,
                        reason: str = "No reason provided"):
        if not member.is_timed_out():
            return await interaction.response.send_message(f"{member.mention} isn't timed out.", ephemeral=True)
        if err := hierarchy_error(interaction, member):
            return await interaction.response.send_message(err, ephemeral=True)
        await interaction.response.defer()

        try:
            await member.timeout(None, reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            return await interaction.followup.send("I don't have permission to remove that timeout.", ephemeral=True)

        case_id = add_case(interaction.guild.id, "Untimeout", member, interaction.user, reason)
        dm_sent = await try_dm(member, dm_embed("Untimeout", interaction.guild, reason, interaction.user, case_id))
        await self.finish(interaction, action_embed("Untimeout", member, interaction.user, reason, case_id, dm_sent))

    # ---------------- Kick ----------------
    @app_commands.command(name="kick", description="Kick a member from the server")
    @app_commands.describe(member="Member to kick", reason="Reason for the kick")
    @app_commands.guild_only()
    @is_moderator()
    async def kick(self, interaction: discord.Interaction, member: discord.Member,
                   reason: str = "No reason provided"):
        if err := hierarchy_error(interaction, member):
            return await interaction.response.send_message(err, ephemeral=True)
        await interaction.response.defer()

        case_id = add_case(interaction.guild.id, "Kick", member, interaction.user, reason)
        # DM first - once they're kicked we may no longer share a server
        dm_sent = await try_dm(member, dm_embed("Kick", interaction.guild, reason, interaction.user, case_id))
        try:
            await member.kick(reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            return await interaction.followup.send("I don't have permission to kick that member "
                                                   "(I need **Kick Members**).", ephemeral=True)
        await self.finish(interaction, action_embed("Kick", member, interaction.user, reason, case_id, dm_sent))

    # ---------------- Ban ----------------
    @app_commands.command(name="ban", description="Ban a user (works for users not in the server too)")
    @app_commands.describe(user="User to ban", reason="Reason for the ban",
                           delete_messages="Delete their messages from the last...")
    @app_commands.choices(delete_messages=[
        app_commands.Choice(name="Don't delete any", value=0),
        app_commands.Choice(name="Last hour", value=3600),
        app_commands.Choice(name="Last 24 hours", value=86400),
        app_commands.Choice(name="Last 7 days", value=604800),
    ])
    @app_commands.guild_only()
    @is_moderator()
    async def ban(self, interaction: discord.Interaction, user: discord.User,
                  reason: str = "No reason provided", delete_messages: int = 0):
        member = interaction.guild.get_member(user.id)
        if member is not None:
            if err := hierarchy_error(interaction, member):
                return await interaction.response.send_message(err, ephemeral=True)
        elif user.id == interaction.user.id:
            return await interaction.response.send_message("You can't ban yourself.", ephemeral=True)
        await interaction.response.defer()

        case_id = add_case(interaction.guild.id, "Ban", user, interaction.user, reason)
        dm_sent = None
        if member is not None:  # can only DM people we share a server with
            dm_sent = await try_dm(user, dm_embed("Ban", interaction.guild, reason, interaction.user, case_id))
        try:
            await interaction.guild.ban(user, reason=f"{interaction.user}: {reason}",
                                        delete_message_seconds=delete_messages)
        except discord.Forbidden:
            return await interaction.followup.send("I don't have permission to ban that user "
                                                   "(I need **Ban Members**).", ephemeral=True)
        await self.finish(interaction, action_embed("Ban", user, interaction.user, reason, case_id, dm_sent))

    # ---------------- Unban ----------------
    @app_commands.command(name="unban", description="Unban a user by their ID")
    @app_commands.describe(user_id="The user's Discord ID", reason="Reason for the unban")
    @app_commands.guild_only()
    @is_moderator()
    async def unban(self, interaction: discord.Interaction, user_id: str, reason: str = "No reason provided"):
        if not user_id.isdigit():
            return await interaction.response.send_message("That's not a valid user ID.", ephemeral=True)
        await interaction.response.defer()
        try:
            user = await self.bot.fetch_user(int(user_id))
            await interaction.guild.unban(user, reason=f"{interaction.user}: {reason}")
        except discord.NotFound:
            return await interaction.followup.send("That user doesn't exist or isn't banned.", ephemeral=True)
        except discord.Forbidden:
            return await interaction.followup.send("I don't have permission to unban users.", ephemeral=True)

        case_id = add_case(interaction.guild.id, "Unban", user, interaction.user, reason)
        await self.finish(interaction, action_embed("Unban", user, interaction.user, reason, case_id, None))

    # ---------------- Case lookup ----------------
    @app_commands.command(name="case", description="Look up a moderation case")
    @app_commands.describe(case_id="Case number")
    @app_commands.guild_only()
    @is_moderator()
    async def case(self, interaction: discord.Interaction, case_id: int):
        case = next((c for c in load_data()["cases"]
                     if c["case"] == case_id and c["guild_id"] == interaction.guild.id), None)
        if case is None:
            return await interaction.response.send_message(f"Case #{case_id} not found.", ephemeral=True)
        ts = int(datetime.fromisoformat(case["timestamp"]).timestamp())
        embed = discord.Embed(title=f"Case #{case_id} | {case['action']}",
                              colour=ACTION_COLOURS.get(case["action"], EMBED_COLOUR))
        embed.add_field(name="User", value=f"<@{case['user_id']}> (`{case['user_id']}`)", inline=True)
        embed.add_field(name="Moderator", value=f"<@{case['moderator_id']}>", inline=True)
        embed.add_field(name="When", value=f"<t:{ts}:F>", inline=False)
        if "duration_seconds" in case:
            embed.add_field(name="Duration", value=format_duration(timedelta(seconds=case["duration_seconds"])))
        embed.add_field(name="Reason", value=case["reason"], inline=False)
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ---------------- Mod history ----------------
    @app_commands.command(name="modlogs", description="View every moderation action taken on a user")
    @app_commands.describe(member="User to look up")
    @app_commands.guild_only()
    @is_moderator()
    async def modlogs(self, interaction: discord.Interaction, member: discord.User):
        cases = [c for c in load_data()["cases"]
                 if c["user_id"] == member.id and c["guild_id"] == interaction.guild.id]
        embed = discord.Embed(title=f"Moderation history for {member}", colour=EMBED_COLOUR)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=FOOTER)
        if not cases:
            embed.description = "✅ No moderation history."
        else:
            lines = []
            for c in reversed(cases[-20:]):
                ts = int(datetime.fromisoformat(c["timestamp"]).timestamp())
                lines.append(f"**#{c['case']}** {c['action']} - <t:{ts}:d> - {c['reason'][:80]}")
            embed.description = f"**Total actions:** {len(cases)}\n\n" + "\n".join(lines)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ---------------- Error handling ----------------
    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        msg = str(error) if isinstance(error, app_commands.CheckFailure) else "Something went wrong running that command."
        if not isinstance(error, app_commands.CheckFailure):
            print(f"[moderation] {type(error).__name__}: {error}")
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
