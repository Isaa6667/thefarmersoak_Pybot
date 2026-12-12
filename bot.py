import os
import traceback

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import settings

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = settings.number("GUILD_ID")

intents = discord.Intents.default()
intents.members = True

# parts of the bot switched off in .env, e.g. DISABLED_MODULES=cohorts,trainingquiz
DISABLED = {name.strip().removesuffix(".py") for name in os.getenv("DISABLED_MODULES", "").split(",") if name.strip()}


class StaffBot(commands.Bot):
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

bot = StaffBot(command_prefix="!", intents=intents, activity=discord.Game("Staff operations"))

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

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing. Add it to your .env file.")

bot.run(TOKEN)