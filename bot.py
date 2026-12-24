import json
import os
import sys
import traceback
import urllib.request

import discord
from discord import app_commands
from discord.ext import commands

import settings

TOKEN = settings.text("DISCORD_TOKEN")
GUILD_ID = settings.number("GUILD_ID")



def can_read_messages() -> bool:
    """whether Message Content is switched on for the bot in the Discord developer portal.
    Asking for it when it's off stops the bot starting at all, so check first."""
    request = urllib.request.Request("https://discord.com/api/v10/applications/@me", headers={
        "Authorization": f"Bot {TOKEN}", "User-Agent": "DiscordBot (https://github.com/Rapptz/discord.py, 2)"})
    try:
        with urllib.request.urlopen(request, timeout=15) as r:
            flags = int(json.load(r).get("flags") or 0)
    except (OSError, ValueError) as e:
        print(f"Couldn't check the bot's intents with Discord ({e}).")
        return False
    return bool(flags & (1 << 18 | 1 << 19))  # on for verified bots | on for smaller ones


if not TOKEN:
    raise SystemExit("DISCORD_TOKEN is missing. Add it to your .env file.")

intents = discord.Intents.default()
intents.members = True
intents.message_content = can_read_messages()
if not intents.message_content:
    print("!! MESSAGE CONTENT INTENT is off, so link, invite and word filters can't work and ticket transcripts "
          "will be blank. Turn it on at discord.com/developers > your bot > Bot, then restart.")

# parts of the bot switched off in config.json, e.g. "DISABLED_MODULES": ["loyalty", "activity"]
DISABLED = {name.strip().removesuffix(".py") for name in settings.text("DISABLED_MODULES").split(",") if name.strip()}


class StaffBot(commands.Bot):
    restart = False  # the dashboard sets this before closing the bot

    async def setup_hook(self):
        self.started = discord.utils.utcnow()
        self.modules_on, self.modules_off = [], []
        for filename in sorted(os.listdir("./commands")):
            if not filename.endswith(".py") or filename.startswith("_"):
                continue
            name = filename[:-3]
            if name in DISABLED:
                self.modules_off.append(name)
                continue
            await self.load_extension(f"commands.{name}")
            self.modules_on.append(name)

        for name in DISABLED - set(self.modules_on) - set(self.modules_off):
            print(f"DISABLED_MODULES has '{name}', but there's no commands/{name}.py")
        if self.modules_off:
            print("Switched off: " + ", ".join(self.modules_off))

        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            print(f"Synced commands to test server {GUILD_ID}")
        else:
            await self.tree.sync()
            print("Synced global commands (may take time to appear)")

bot = StaffBot(command_prefix="!", intents=intents, activity=discord.Game("The Farmers Oak"))

@bot.event
async def on_ready():
    print(f"Online as {bot.user} (ID: {bot.user.id})")


@bot.tree.error
async def on_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """one place that tells people why a command didn't work"""
    if isinstance(error, app_commands.CommandInvokeError):
        # a bug or an outside service failing: log it, keep the message vague
        name = interaction.command.qualified_name if interaction.command else "?"
        print(f"[/{name}] {type(error.original).__name__}: {error.original}")
        traceback.print_exception(error.original)
        message = "Something went wrong there. Try again in a minute, and tell Management if it keeps happening."
    elif isinstance(error, app_commands.CommandOnCooldown):
        message = f"Slow down a bit, you can use that again in {int(error.retry_after) + 1} seconds."
    else:
        # not allowed, cooldowns, bad input: the error already says what's wrong
        message = str(error) or "You can't use that command."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass

bot.run(TOKEN)

if bot.restart:
    print("Restarting...", flush=True)
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], settings.START_ENV)
