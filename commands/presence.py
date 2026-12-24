"""
The bot's Discord status. It shows "Playing The Farmers Oak", then rotates every PRESENCE_SECONDS through
the live player count from Roblox and the game link.

Discord doesn't let bots have clickable links in their status (only Twitch/YouTube streams can),
so the link is shown as text people can copy.

config.json (all optional):
    GAME_LINK=https://www.roblox.com/games/122905746336727/The-Farmers-Oak
    PRESENCE_SECONDS=30
    PRESENCE_EXTRA=Book a table with /book | Join our staff team!     (extra lines, split with |)
"""
import discord
from discord.ext import commands, tasks

import roblox
import settings

GAME_NAME = "The Farmers Oak"
GAME_LINK = settings.text("GAME_LINK", "https://www.roblox.com/games/122905746336727/The-Farmers-Oak")
EVERY = max(15, settings.number("PRESENCE_SECONDS", 30))
EXTRA = [line.strip() for line in settings.text("PRESENCE_EXTRA").split("|") if line.strip()]


def short_link(link: str) -> str:
    """roblox.com/games/122905746336727 - shorter, and still works when typed in"""
    link = link.split("://", 1)[-1].removeprefix("www.")
    parts = link.split("/")
    return "/".join(parts[:3]) if len(parts) >= 3 and parts[1] == "games" else link


async def players_in_game() -> int | None:
    """how many people are in the game right now (None if Roblox doesn't answer)"""
    try:
        data = await roblox.request("GET", "https://games.roblox.com/v1/games", keyed=False,
                                    params={"universeIds": roblox.UNIVERSE_ID}) or {}
        games = data.get("data") or []
        return int(games[0].get("playing", 0)) if games else None
    except roblox.ERRORS:
        return None


def statuses(playing: int | None) -> list[discord.BaseActivity]:
    out: list[discord.BaseActivity] = [discord.Game(GAME_NAME)]
    if playing:
        word = "guest" if playing == 1 else "guests"
        out.append(discord.Activity(type=discord.ActivityType.watching, name=f"{playing} {word} at {GAME_NAME}"))
    elif playing == 0:
        out.append(discord.Activity(type=discord.ActivityType.watching, name=f"for guests at {GAME_NAME}"))
    out.append(discord.CustomActivity(name=f"🍺 Visit us: {short_link(GAME_LINK)}"))
    out += [discord.CustomActivity(name=line[:128]) for line in EXTRA]
    return out


class Presence(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.step = 0
        self.playing: int | None = None
        self.checked = 0

    async def cog_load(self):
        self.rotate.change_interval(seconds=EVERY)
        self.rotate.start()

    async def cog_unload(self):
        self.rotate.cancel()

    @tasks.loop(seconds=30)
    async def rotate(self):
        try:
            # the player count only needs checking every couple of minutes
            if self.checked % max(1, 120 // EVERY) == 0:
                self.playing = await players_in_game()
            self.checked += 1
            options = statuses(self.playing)
            activity = options[self.step % len(options)]
            self.step += 1
            await self.bot.change_presence(status=discord.Status.online, activity=activity)
        except Exception as e:  # an error escaping a loop stops it for good
            print(f"[presence] couldn't update the status: {type(e).__name__}: {e}")

    @rotate.before_loop
    async def before_rotate(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Presence(bot))
