"""
/loyalty: the pub's loyalty points from the game, in Discord.

    /loyalty me                       your card: points, tier, streak, rewards (needs your Roblox account linked)
    /loyalty check <roblox name>      someone's card (staff)
    /loyalty give <roblox name> ...   add points, with a reason (Management)
    /loyalty take <roblox name> ...   remove points, with a reason (Management)
    /loyalty leaderboard              top 10 by lifetime points
    /loyalty rewards                  what points can be spent on, and the tiers

The game keeps the points (ServerScriptService.LoyalityServer, data store POS_Loyalty_v1):
    Player_<userId>   points they can spend
    Stats_<userId>    lifetime points, visits, streak
    Meta_Info         rewards and tiers, written by the game when a server starts
and the leaderboard in the ordered data store POS_Loyalty_Lifetime_v1.

Gifts reach players already in the game through the MessagingService topic "LoyaltyGift".
Points given or taken here don't count towards tiers (only spending in the pub and visiting do).

ROBLOX_API_KEY needs, for this universe:
    universe-datastores.objects:read and :update on POS_Loyalty_v1
    universe.ordered-data-store.scope.entry:read on POS_Loyalty_Lifetime_v1
    universe-messaging-service:publish
"""
import json
import os
from datetime import datetime, timezone
from urllib.parse import quote

import discord
from discord import app_commands
from discord.ext import commands

import perms
import roblox
import settings
from commands.hr import roblox_account

STORE = settings.text("LOYALTY_DATASTORE", "POS_Loyalty_v1")
BOARD = settings.text("LOYALTY_LEADERBOARD_STORE", "POS_Loyalty_Lifetime_v1")
LOG_CHANNEL_ID = settings.number("LOYALTY_LOG_CHANNEL_ID")
MAX_CHANGE = 100_000
GAME_LINK = os.getenv("GAME_LINK", "https://www.roblox.com/games/122905746336727/The-Farmers-Oak")

GREEN = discord.Colour(0x355E3B)
TIER_COLOURS = {"Bronze": 0xB0784A, "Silver": 0xBEC4CC, "Gold": 0xECBE3C, "Platinum": 0x96DCEB}
# used until a game server has written Meta_Info
DEFAULT_TIERS = [
    {"name": "Bronze", "lifetime": 0, "multiplier": 1},
    {"name": "Silver", "lifetime": 5000, "multiplier": 1.1},
    {"name": "Gold", "lifetime": 20000, "multiplier": 1.25},
    {"name": "Platinum", "lifetime": 50000, "multiplier": 1.5},
]


def base() -> str:
    return f"https://apis.roblox.com/cloud/v2/universes/{roblox.UNIVERSE_ID}"


def entry_url(key: str) -> str:
    return f"{base()}/data-stores/{quote(STORE, safe='')}/entries/{quote(key, safe='')}"


def unpack(data):
    """the value out of an Open Cloud entry reply (sometimes it comes back as a JSON string)"""
    if not data or data.get("state") == "DELETED":
        return None
    value = data.get("value")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    return value


async def read(key: str):
    return unpack(await roblox.request("GET", entry_url(key), missing_ok=True))


async def balance(user_id: int) -> int:
    value = await read(f"Player_{user_id}")
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def stats(user_id: int, points: int) -> dict:
    value = await read(f"Stats_{user_id}")
    s = value if isinstance(value, dict) else {"lifetime": points}  # not on the new system yet: the game does the same
    for k in ("lifetime", "visits", "streak", "bestStreak", "lastDay"):
        s.setdefault(k, 0)
    return s


async def meta() -> dict:
    value = await read("Meta_Info")
    value = value if isinstance(value, dict) else {}
    value.setdefault("tiers", DEFAULT_TIERS)
    value.setdefault("rewards", [])
    return value


def tier_for(tiers: list[dict], lifetime: int) -> tuple[dict, dict | None]:
    current, nxt = tiers[0], None
    for i, t in enumerate(tiers):
        if lifetime >= t["lifetime"]:
            current = t
            nxt = tiers[i + 1] if i + 1 < len(tiers) else None
    return current, nxt


async def change(user_id: int, amount: int) -> int:
    """add (or with a negative amount, take) points in one step on Roblox's side. Returns the new balance."""
    data = await roblox.request("POST", entry_url(f"Player_{user_id}") + ":increment", json={"amount": amount})
    try:
        return int(unpack(data) or 0)
    except (TypeError, ValueError):
        return await balance(user_id)


async def tell_game(user_id: int, points: int, reason: str):
    """let the player know straight away if they're in a server. Not being in the game isn't a problem."""
    message = json.dumps({"userId": user_id, "points": points, "reason": reason[:80]})
    try:
        await roblox.request("POST", f"{base()}:publishMessage", json={"topic": "LoyaltyGift", "message": message})
    except roblox.ERRORS as e:
        print(f"[loyalty] couldn't tell the game about the change: {e}")


def comma(n) -> str:
    return f"{int(n):,}"


def bar(fraction: float, width: int = 14) -> str:
    filled = max(0, min(width, round(fraction * width)))
    return "█" * filled + "░" * (width - filled)


async def card(user_id: int, name: str) -> discord.Embed:
    points = await balance(user_id)
    s = await stats(user_id, points)
    info = await meta()
    tier, nxt = tier_for(info["tiers"], s["lifetime"])
    e = discord.Embed(title=f"{name}'s loyalty card", colour=discord.Colour(TIER_COLOURS.get(tier["name"], 0x355E3B)))
    e.set_thumbnail(url=f"https://www.roblox.com/headshot-thumbnail/image?userId={user_id}&width=150&height=150&format=png")
    bonus = round((tier.get("multiplier", 1) - 1) * 100)
    e.add_field(name="Points to spend", value=f"**{comma(points)}**", inline=True)
    e.add_field(name="Tier", value=f"**{tier['name']}**" + (f"\n+{bonus}% points" if bonus > 0 else ""), inline=True)
    e.add_field(name="Lifetime", value=comma(s["lifetime"]), inline=True)
    if nxt:
        span = max(1, nxt["lifetime"] - tier["lifetime"])
        done = (s["lifetime"] - tier["lifetime"]) / span
        e.add_field(name=f"Next: {nxt['name']}",
                    value=f"`{bar(done)}` {comma(nxt['lifetime'] - s['lifetime'])} to go", inline=False)
    else:
        e.add_field(name="Top tier", value="Nothing left to unlock, thank you for being a regular!", inline=False)
    e.add_field(name="Visits", value=comma(s["visits"]), inline=True)
    e.add_field(name="Streak", value=f"{s['streak']} days (best {s['bestStreak']})", inline=True)
    tier_order = [t["name"] for t in info["tiers"]]

    def unlocked(r):
        need = r.get("minTier")
        return not need or need not in tier_order or tier_order.index(tier["name"]) >= tier_order.index(need)
    ready = [r["name"] for r in info["rewards"] if points >= r["points"] and unlocked(r)]
    if info["rewards"]:
        e.add_field(name="Can spend on", value=", ".join(ready) if ready else "Nothing yet, keep visiting!", inline=True)
    e.set_footer(text="Spend points at the till: ask a member of staff")
    return e


class Loyalty(commands.GroupCog, group_name="loyalty", group_description="The pub's loyalty points"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def find(self, interaction: discord.Interaction, username: str) -> tuple[int, str] | None:
        try:
            found = await roblox.find_user(username)
        except roblox.ERRORS as e:
            await self.say(interaction, f"Couldn't look that name up on Roblox: {e}")
            return None
        if not found:
            await self.say(interaction, f"There's no Roblox account called **{discord.utils.escape_markdown(username)}**.")
        return found

    @staticmethod
    async def say(interaction: discord.Interaction, text: str = None, **kw):
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True, **kw)
        else:
            await interaction.response.send_message(text, ephemeral=True, **kw)

    async def log(self, embed: discord.Embed):
        if not LOG_CHANNEL_ID:
            return
        channel = self.bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            try:
                await channel.send(embed=embed)
            except discord.HTTPException as e:
                print(f"[loyalty] couldn't post in the log channel: {e}")

    @app_commands.command(name="me", description="Your loyalty card: points, tier and rewards")
    @app_commands.guild_only()
    async def me(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        account = await roblox_account(interaction.guild_id, interaction.user)
        if not account:
            await self.say(interaction, "I can't find your Roblox account. Verify with Bloxlink first, then try again.")
            return
        try:
            await self.say(interaction, embed=await card(account["id"], account["name"]))
        except roblox.ERRORS as e:
            await self.say(interaction, f"Loyalty is busy right now, try again in a minute. ({e})")

    @app_commands.command(name="check", description="Look at someone's loyalty card")
    @app_commands.describe(username="their Roblox username")
    @perms.staff_only()
    async def check(self, interaction: discord.Interaction, username: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        found = await self.find(interaction, username)
        if not found:
            return
        try:
            await self.say(interaction, embed=await card(*found))
        except roblox.ERRORS as e:
            await self.say(interaction, f"Loyalty is busy right now, try again in a minute. ({e})")

    async def adjust(self, interaction: discord.Interaction, username: str, points: int, reason: str, giving: bool):
        await interaction.response.defer(ephemeral=True, thinking=True)
        found = await self.find(interaction, username)
        if not found:
            return
        user_id, name = found
        try:
            if giving:
                new = await change(user_id, points)
                moved = points
            else:
                have = await balance(user_id)
                moved = min(points, have)  # never below 0
                if moved <= 0:
                    await self.say(interaction, f"**{name}** has no points to take.")
                    return
                new = await change(user_id, -moved)
        except roblox.ERRORS as e:
            await self.say(interaction, f"That didn't go through, nothing was changed. ({e})")
            return
        await tell_game(user_id, moved if giving else -moved, reason)

        verb = "Gave" if giving else "Took"
        await self.say(interaction, f"{verb} **{comma(moved)}** points {'to' if giving else 'from'} **{name}**. "
                                    f"They now have **{comma(new)}**.")
        e = discord.Embed(title=f"Loyalty points {'given' if giving else 'taken'}",
                          colour=discord.Colour.green() if giving else discord.Colour.orange(),
                          timestamp=datetime.now(timezone.utc))
        e.add_field(name="Player", value=f"{name} (`{user_id}`)", inline=True)
        e.add_field(name="Points", value=f"{'+' if giving else '-'}{comma(moved)} → {comma(new)}", inline=True)
        e.add_field(name="By", value=interaction.user.mention, inline=True)
        e.add_field(name="Reason", value=reason, inline=False)
        await self.log(e)

    @app_commands.command(name="give", description="Give someone loyalty points")
    @app_commands.describe(username="their Roblox username", points="how many", reason="why (they'll see this in game)")
    @perms.management_only()
    async def give(self, interaction: discord.Interaction, username: str,
                   points: app_commands.Range[int, 1, MAX_CHANGE], reason: app_commands.Range[str, 3, 200]):
        await self.adjust(interaction, username, points, reason, giving=True)

    @app_commands.command(name="take", description="Take loyalty points off someone")
    @app_commands.describe(username="their Roblox username", points="how many", reason="why (they'll see this in game)")
    @perms.management_only()
    async def take(self, interaction: discord.Interaction, username: str,
                   points: app_commands.Range[int, 1, MAX_CHANGE], reason: app_commands.Range[str, 3, 200]):
        await self.adjust(interaction, username, points, reason, giving=False)

    @app_commands.command(name="leaderboard", description="The pub's top regulars by lifetime points")
    async def leaderboard(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        try:
            data = await roblox.request(
                "GET", f"{base()}/ordered-data-stores/{quote(BOARD, safe='')}/scopes/global/entries",
                params={"maxPageSize": "10", "orderBy": "value desc"}) or {}
            rows = data.get("orderedDataStoreEntries", [])
            ids = [int(r["id"]) for r in rows if str(r.get("id", "")).isdigit()]
            names = {}
            if ids:
                found = await roblox.request("POST", "https://users.roblox.com/v1/users", keyed=False,
                                             json={"userIds": ids, "excludeBannedUsers": False}) or {}
                names = {u["id"]: u["name"] for u in found.get("data", [])}
            info = await meta()
        except roblox.ERRORS as e:
            await interaction.followup.send(f"Couldn't load the leaderboard right now. ({e})")
            return
        if not rows:
            await interaction.followup.send("Nobody's on the leaderboard yet. Visit the pub and spend some points!")
            return
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, r in enumerate(rows, 1):
            uid = int(r["id"])
            lifetime = int(r.get("value", 0))
            tier, _ = tier_for(info["tiers"], lifetime)
            lines.append(f"{medals.get(i, f'`{i}.`')} **{discord.utils.escape_markdown(names.get(uid, str(uid)))}** "
                         f"- {comma(lifetime)} pts ({tier['name']})")
        e = discord.Embed(title="Top regulars at The Farmers Oak", description="\n".join(lines), colour=GREEN)
        e.set_footer(text="Lifetime points: everything earned in the pub")
        await interaction.followup.send(embed=e)

    @app_commands.command(name="rewards", description="What loyalty points can be spent on, and the tiers")
    async def rewards(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            info = await meta()
        except roblox.ERRORS as e:
            await self.say(interaction, f"Couldn't load the rewards right now. ({e})")
            return
        e = discord.Embed(title="Loyalty rewards", colour=GREEN,
                          description=f"Earn **{info.get('pointsPerPound', 100)} points per £1** spent in the pub. "
                                      f"[Visit the pub]({GAME_LINK})")
        if info["rewards"]:
            def line(r):
                extra = r.get("note") or (f"{r['minTier']} members" if r.get("minTier") else "")
                return f"**{r['name']}**: {comma(r['points'])} points" + (f" ({extra})" if extra else "")
            e.add_field(name="Spend points on", inline=False, value="\n".join(line(r) for r in info["rewards"])[:1024])
        e.add_field(name="Tiers (by lifetime points)", inline=False, value="\n".join(
            f"**{t['name']}**: {comma(t['lifetime'])}+" + (f" (+{round((t['multiplier'] - 1) * 100)}% points)" if t["multiplier"] > 1 else "")
            for t in info["tiers"]))
        if info.get("dailyPoints"):
            extra = (f"\n{info['streakDays']} days in a row: +{info['streakBonus']} bonus"
                     if info.get("streakDays") and info.get("streakBonus") else "")
            e.add_field(name="Visiting", inline=False,
                        value=f"Stay {info.get('dailyMinutes', 10)} minutes a day: +{info['dailyPoints']} points{extra}")
        if info.get("bonusTimes"):
            e.add_field(name="Bonus times (UK)", inline=False, value="\n".join(
                f"**{b['name']}**: {b['day']} {b['from']:02d}:00-{b['to']:02d}:00, x{b['multiplier']:g} points"
                for b in info["bonusTimes"]))
        await self.say(interaction, embed=e)


async def setup(bot: commands.Bot):
    await bot.add_cog(Loyalty(bot))
