"""
How the bot's embeds look, kept in one place so every part of the bot matches.

    style.embed("Leave request #4", section="Leave")
    style.embed("Case #12 | Ban", colour=style.RED, section="Moderation", log=True)
    style.embed("Book a table at The Farmers Oak")                 # guests see this: no section

The house rules:
- Titles are sentence case and say what the thing is. Add detail after " | ":
  "Game ban | Username", "Case #12 | Warn". The pub's name goes in the footer, not the title.
- Footers read "The Farmers Oak | <section>" on staff things, and just "The Farmers Oak" on
  things guests see. Counts and hints go in front: "12 bookings | The Farmers Oak | Bookings".
- Colour means something. GREEN for anything normal, SUCCESS when something was approved,
  passed, given or lifted, AMBER while waiting and for warnings, RED when something was denied,
  failed, taken away or banned, GREY once it's over.
- Posts in log channels, and DMs about something done to someone, get a timestamp (log=True).
  Lookups and menus don't need one.
"""
import discord

BRAND = "The Farmers Oak"

GREEN = discord.Colour(0x355E3B)    # the pub's green, the default
SUCCESS = discord.Colour(0x3B8C4A)  # approved, passed, given, lifted
AMBER = discord.Colour(0xD69628)    # waiting, warnings, timeouts
RED = discord.Colour(0xBE3C32)      # denied, failed, removed, bans
GREY = discord.Colour(0x979C9F)     # ended, closed


def footer(section: str | None = None, note: str | None = None) -> str:
    """'12 bookings | The Farmers Oak | Bookings'"""
    return " | ".join(part for part in (note, BRAND, section) if part)


def embed(title: str | None = None, description: str | None = None, *, colour: discord.Colour = GREEN,
          section: str | None = None, note: str | None = None, log: bool = False) -> discord.Embed:
    e = discord.Embed(title=title, description=description, colour=colour,
                      timestamp=discord.utils.utcnow() if log else None)
    e.set_footer(text=footer(section, note))
    return e


def set_note(e: discord.Embed, note: str | None, section: str | None = None) -> discord.Embed:
    """put a count or hint in front of the footer, keeping the brand and section"""
    e.set_footer(text=footer(section, note))
    return e
