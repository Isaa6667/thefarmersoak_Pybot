"""
Support tickets: private channels between a member and staff.

/ticket panel                 Management: post the message people open tickets from
/ticket new                   anyone: open a ticket without the panel
/ticket close                 staff (or whoever opened it): close this ticket
/ticket closerequest          staff: ask the member if it can be closed
/ticket status                Management: set the panel to open (green), busy (amber) or closed (red)
/ticket claim                 staff: say you're dealing with it, or hand it back
/ticket add, remove           staff: let someone else in, or take them out
/ticket rename, transfer      staff: rename the channel, change its type
/tags                         staff: post a saved reply, like the greeting
/ticket list                  staff: open tickets
/ticket block, unblock        moderators: stop someone opening tickets

Closing saves a transcript in transcripts/, posts it in the ticket log and deletes the channel. If the
transcript can't be saved the channel stays, so nothing is lost.

Ticket types, questions, who handles each and everything else are in config.json under "tickets", or on
the dashboard. Changes apply straight away, and panels already posted update themselves.
"""
import asyncio
import html
import io
import re
import time
import traceback
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

import jsonfile
import perms
import settings
import style

DATA_FILE = "tickets_data.json"
TRANSCRIPTS = Path("transcripts")
SECTION = "Tickets"
STATUSES = {
    "open": ("\U0001F7E2 **Open**", "Our team is available and responding to tickets as normal."),
    "busy": ("\U0001F7E0 **Busy**", "Tickets are open, but response times may be longer than usual."),
    "closed": ("\U0001F534 **Closed**", "We are not accepting new tickets at this time. Please try again later."),
}
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
IMAGE_LIMIT, TICKET_LIMIT = 8_000_000, 25_000_000  # bytes kept per picture, and per ticket
WARNING = 24 * 3600  # how long people get after the "still there?" message, or half the wait if that's shorter

lock = asyncio.Lock()  # one change to the file at a time


class TicketError(Exception):
    """something the person should be told"""


def load() -> dict:
    return jsonfile.load(DATA_FILE, {"next": 1, "items": {}, "blocked": [], "panels": []})


def save(data: dict):
    jsonfile.save(DATA_FILE, data)


def get_type(type_id: str) -> dict | None:
    return next((t for t in settings.get("tickets")["types"] if t["id"] == type_id), None)


def handler_roles(type_id: str) -> set[int]:
    """the roles that deal with a type of ticket. Management and Landlords are always in there."""
    t = get_type(type_id)
    own = {int(r) for r in t["staff_role_ids"]} if t else set()
    return (own or perms.mod_roles()) | perms.management_roles() | perms.landlord_roles()


def handles(member, type_id: str) -> bool:
    return perms.is_management(member) or perms.has_any(member, handler_roles(type_id))


def by_channel(data: dict, channel_id: int) -> tuple[str, dict] | tuple[None, None]:
    return next(((n, t) for n, t in data["items"].items()
                 if t["channel_id"] == channel_id and t["status"] != "closed"), (None, None))


async def answer(interaction: discord.Interaction, text: str):
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(text, ephemeral=True)


async def log(client, e: discord.Embed, file: discord.File | None = None):
    channel_id = settings.get("tickets")["log_channel_id"]
    channel = client.get_channel(int(channel_id)) if channel_id else None
    if channel is None:
        return
    try:
        await channel.send(embed=e, **({"file": file} if file else {}))
    except discord.HTTPException as err:
        print(f"[tickets] couldn't post in the log channel: {err}")


# ---------------------------------------------------------------- transcripts
STYLE = """body{font:15px/1.5 system-ui,sans-serif;max-width:820px;margin:2rem auto;padding:0 1rem;color:#222;background:#fafaf7}
h1{font-size:1.4rem;margin-bottom:0}.about{color:#666}.m{padding:.6rem 0;border-top:1px solid #e4e4dd}
.m b{color:#355e3b}.m time{color:#888;font-size:.8rem;margin-left:.5rem}.t{white-space:pre-wrap;overflow-wrap:anywhere}
.e{border-left:3px solid #355e3b;padding-left:.7rem;margin:.4rem 0}img{max-width:100%;max-height:420px;display:block;margin:.4rem 0}"""


async def write_transcript(channel: discord.TextChannel, num: str, t: dict, reason: str) -> tuple[Path, int]:
    """save the whole ticket as a web page. Everything people typed is escaped, so it can't run anything."""
    def esc(s):
        return html.escape(str(s))

    folder = TRANSCRIPTS / num
    folder.mkdir(parents=True, exist_ok=True)
    rows, count, kept = [], 0, 0
    async for m in channel.history(limit=None, oldest_first=True):
        count += 1
        parts = [f'<div class="t">{esc(m.clean_content)}</div>'] if m.content else []
        for e in m.embeds:
            bits = [f"<b>{esc(e.title)}</b>"] if e.title else []
            bits += [esc(e.description)] if e.description else []
            bits += [f"<b>{esc(f.name)}</b>\n{esc(f.value)}" for f in e.fields]
            if bits:
                parts.append('<div class="t e">' + "\n".join(bits) + "</div>")
        for a in m.attachments:
            # pictures are often the evidence, and Discord deletes them along with the channel
            ending = Path(a.filename).suffix.lower()
            saved = False
            if ending in IMAGES and a.size <= IMAGE_LIMIT and kept + a.size <= TICKET_LIMIT:
                name = f"{a.id}{ending}"
                try:
                    await a.save(folder / name)
                    kept, saved = kept + a.size, True
                    parts.append(f'<img src="{name}" alt="{esc(a.filename)}">')
                except (discord.HTTPException, OSError) as e:
                    print(f"[tickets] couldn't keep {a.filename} from ticket {num}: {e}")
            if not saved:
                parts.append(f'<div class="t e">File, not kept: {esc(a.filename)}</div>')
        rows.append(f'<div class="m"><b>{esc(m.author.display_name)}</b> <small>{esc(m.author)}</small>'
                    f'<time>{m.created_at:%d/%m/%Y %H:%M} UTC</time>{"".join(parts)}</div>')
    page = (f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Ticket #{num}</title><style>{STYLE}</style>'
            f'<h1>Ticket #{num} | {esc(t["type_name"])}</h1><p class="about">Opened by {esc(t["opener_name"])} '
            f'({t["opener_id"]}). Closed: {esc(reason)}</p>{"".join(rows)}</html>')
    file = folder / "index.html"
    file.write_text(page, encoding="utf-8")
    return file, count


# ---------------------------------------------------------------- opening
def overwrites(guild: discord.Guild, opener: discord.abc.Snowflake, type_id: str) -> dict:
    allowed = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                          attach_files=True, embed_links=True)
    out = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                              attach_files=True, embed_links=True, manage_channels=True),
        opener: allowed,
    }
    for role_id in handler_roles(type_id):
        role = guild.get_role(role_id)
        if role:
            out[role] = allowed
    return out


def category_for(guild: discord.Guild, t: dict) -> discord.CategoryChannel | None:
    wanted = t["category_id"] or settings.get("tickets")["category_id"]
    category = guild.get_channel(int(wanted)) if wanted else None
    # Discord allows 50 channels in a category. Past that the ticket still opens, just outside it.
    if isinstance(category, discord.CategoryChannel) and len(category.channels) < 50:
        return category
    return None


def is_ticket_channel(channel) -> bool:
    """an open ticket, or anything in a ticket category (threads count as the channel they're in)"""
    if isinstance(channel, discord.Thread):
        channel = channel.parent
    if channel is None:
        return False
    config = settings.get("tickets")
    categories = {str(config["category_id"])} | {str(t["category_id"]) for t in config["types"]}
    if str(getattr(channel, "category_id", None)) in categories:
        return True
    # tickets can also be outside the category, if it's full or was never set
    return any(i["channel_id"] == channel.id and i["status"] != "closed" for i in load()["items"].values())


def check_can_open(member: discord.Member, type_id: str, data: dict) -> dict:
    t = get_type(type_id)
    if t is None:
        raise TicketError("This ticket type is no longer available.")
    if settings.get("tickets")["status"] == "closed":
        raise TicketError("We are not accepting new tickets at this time. Please try again later.")
    if member.id in data["blocked"]:
        raise TicketError("You are currently unable to open tickets. Please contact Management if you believe this is an error.")
    mine = [i for i in data["items"].values() if i["opener_id"] == member.id and i["status"] != "closed"
            and member.guild.get_channel(i["channel_id"])]
    if len(mine) >= settings.get("tickets")["max_open"]:
        raise TicketError(f"You already have an open ticket: <#{mine[-1]['channel_id']}>. Please continue your enquiry there.")
    return t


async def open_ticket(client, member: discord.Member, type_id: str, answers: list[tuple[str, str]]) -> discord.TextChannel:
    guild, config = member.guild, settings.get("tickets")
    async with lock:  # held while the channel is made, so pressing twice can't open two
        data = load()
        t = check_can_open(member, type_id, data)
        num = data["next"]
        try:
            channel = await guild.create_text_channel(
                f"ticket-{num:04d}", category=category_for(guild, t), overwrites=overwrites(guild, member, type_id),
                topic=f"{t['name']} | opened by {member} ({member.id})", reason=f"Ticket #{num} for {member}")
        except discord.Forbidden:
            raise TicketError("Your ticket could not be opened. Please inform Management that the bot requires the "
                              "**Manage Channels** and **Manage Roles** permissions.")
        except discord.HTTPException as e:
            print(f"[tickets] couldn't make a channel: {e}")
            raise TicketError("Your ticket could not be opened. Please try again shortly.")
        data["next"] += 1
        data["items"][str(num)] = {
            "type": type_id, "type_name": t["name"], "opener_id": member.id, "opener_name": str(member),
            "channel_id": channel.id, "status": "open", "claimed_by": None, "opened_at": int(time.time()),
            "closed_at": None, "closed_by": None, "reason": "", "rating": None, "warned_at": None,
        }
        save(data)

    e = style.embed(f"Ticket #{num} | {t['name']}", t["welcome"] or (
        "Thank you for contacting The Farmers Oak Support Centre. A member of our team will be with you as soon as possible."),
                    section=SECTION)
    for question, reply in answers:
        e.add_field(name=question, value=reply[:1024] or "Not provided", inline=False)
    e.set_thumbnail(url=member.display_avatar.url)
    pings = ""
    if config["ping_on_open"]:
        own = {int(r) for r in t["staff_role_ids"]} or perms.mod_roles()
        pings = " ".join(f"<@&{r}>" for r in own if guild.get_role(r))
    try:
        first = await channel.send(f"{member.mention} {pings}".strip(), embed=e, view=ticket_view(num),
                                   allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False)
                                   if config["ping_on_open"] else discord.AllowedMentions.none())
        await first.pin()
    except discord.HTTPException as err:
        print(f"[tickets] ticket {num} is open, but its first message had a problem: {err}")
    entry = style.embed(f"Ticket #{num} opened | {t['name']}", colour=style.AMBER, section=SECTION, log=True)
    entry.add_field(name="Opened by", value=f"{member.mention} (`{member.id}`)")
    entry.add_field(name="Channel", value=channel.mention)
    await log(client, entry)
    return channel


class QuestionForm(discord.ui.Modal):
    def __init__(self, t: dict):
        super().__init__(title=t["name"][:45])
        self.type_id = t["id"]
        self.inputs = []
        for q in t["questions"]:
            box = discord.ui.TextInput(label=q["label"], required=q["required"], max_length=1000,
                                       style=discord.TextStyle.paragraph if q["long"] else discord.TextStyle.short)
            self.inputs.append(box)
            self.add_item(box)

    async def on_submit(self, interaction: discord.Interaction):
        await finish_opening(interaction, self.type_id, [(b.label, b.value.strip()) for b in self.inputs])


async def finish_opening(interaction: discord.Interaction, type_id: str, answers: list):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        channel = await open_ticket(interaction.client, interaction.user, type_id, answers)
    except TicketError as e:
        return await answer(interaction, str(e))
    await answer(interaction, f"Your ticket has been opened: {channel.mention}")


async def begin(interaction: discord.Interaction, type_id: str):
    try:
        t = check_can_open(interaction.user, type_id, load())
    except TicketError as e:
        return await answer(interaction, str(e))
    if t["questions"]:
        await interaction.response.send_modal(QuestionForm(t))
    else:
        await finish_opening(interaction, type_id, [])


# ---------------------------------------------------------------- closing
async def close_ticket(client, num: str, by: str, reason: str):
    """save the transcript, tell everyone, delete the channel. Raises TicketError if it has to stay open."""
    async with lock:
        data = load()
        t = data["items"].get(num)
        if not t or t["status"] == "closed":
            raise TicketError("This ticket has already been closed.")
        if t["status"] == "closing":
            raise TicketError("This ticket is already being closed.")
        t["status"] = "closing"
        save(data)

    channel = client.get_channel(t["channel_id"])
    count, file, done = 0, None, False
    try:
        if channel:
            try:
                file, count = await write_transcript(channel, num, t, reason)
            except (discord.HTTPException, OSError) as e:
                print(f"[tickets] transcript for {num} failed: {e}")
                raise TicketError("The transcript could not be saved, so this ticket has been left open. Please try again shortly.")
            try:
                await channel.delete(reason=f"Ticket #{num} closed by {by}")
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                raise TicketError(f"The channel could not be deleted, so this ticket remains open. ({e.text or e})")
        done = True
    finally:
        async with lock:
            data = load()
            t = data["items"][num]
            t["status"] = "closed" if done else "open"
            if done:
                t.update(closed_at=int(time.time()), closed_by=by, reason=reason, messages=count)
            save(data)

    e = style.embed(f"Ticket #{num} closed | {t['type_name']}", colour=style.GREY, section=SECTION, log=True)
    e.add_field(name="Opened by", value=f"<@{t['opener_id']}> (`{t['opener_id']}`)")
    e.add_field(name="Closed by", value=by)
    e.add_field(name="Claimed by", value=f"<@{t['claimed_by']}>" if t["claimed_by"] else "Nobody")
    e.add_field(name="Messages", value=str(count))
    e.add_field(name="Reason", value=reason[:1024], inline=False)
    attachment = discord.File(io.BytesIO(file.read_bytes()), f"ticket-{num}.html") if file else None
    await log(client, e, attachment)

    dm = style.embed(f"Your ticket has been closed | {t['type_name']}",
                     f"Thank you for contacting The Farmers Oak Support Centre. Ticket #{num} has now been closed.", colour=style.GREY, log=True)
    dm.add_field(name="Reason", value=reason[:1024], inline=False)
    view = discord.utils.MISSING
    if settings.get("tickets")["ask_rating"]:
        dm.add_field(name="Feedback", value="Please rate the support you received, from 1 (poor) to 5 (excellent).", inline=False)
        view = discord.ui.View(timeout=None)
        for stars in range(1, 6):
            view.add_item(RateButton(int(num), stars))
    try:
        user = client.get_user(t["opener_id"]) or await client.fetch_user(t["opener_id"])
        await user.send(embed=dm, view=view)
    except discord.HTTPException:
        pass  # DMs closed


async def close_from(interaction: discord.Interaction, num: str, reason: str):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await close_ticket(interaction.client, num, str(interaction.user), reason or "No reason was provided.")
    except TicketError as e:
        await answer(interaction, str(e))
    # otherwise the channel, and this reply with it, is gone


def can_close(member, t: dict) -> bool:
    return handles(member, t["type"]) or (member.id == t["opener_id"] and settings.get("tickets")["members_can_close"])


class ReasonPicker(discord.ui.Select):
    """the ready-made reasons, plus one for writing your own"""

    def __init__(self, num: str, reasons: list[str]):
        super().__init__(placeholder="Select a reason", options=[
            *(discord.SelectOption(label=r, value=str(i)) for i, r in enumerate(reasons)),
            discord.SelectOption(label="Write a different reason...", value="own")])
        self.num, self.reasons = num, reasons

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "own":
            return await interaction.response.send_modal(CloseForm(self.num))
        await close_from(interaction, self.num, self.reasons[int(self.values[0])])


async def ask_reason(interaction: discord.Interaction, num: str, t: dict):
    """staff pick a reason. Members closing their own ticket just get the box to type in."""
    reasons = settings.get("tickets")["close_reasons"]
    if not reasons or not handles(interaction.user, t["type"]):
        return await interaction.response.send_modal(CloseForm(num))
    view = discord.ui.View(timeout=300)
    view.add_item(ReasonPicker(num, reasons))
    await interaction.response.send_message("Please select a reason for closing this ticket.", view=view, ephemeral=True)


class CloseForm(discord.ui.Modal, title="Close this ticket"):
    reason = discord.ui.TextInput(label="Reason (optional)", required=False, max_length=500, style=discord.TextStyle.paragraph)

    def __init__(self, num: str):
        super().__init__()
        self.num = num

    async def on_submit(self, interaction: discord.Interaction):
        await close_from(interaction, self.num, self.reason.value.strip())


async def claim(interaction: discord.Interaction, num: str):
    async with lock:
        data = load()
        t = data["items"].get(num)
        if not t or t["status"] != "open":
            return await answer(interaction, "This ticket is not open.")
        if not handles(interaction.user, t["type"]):
            return await answer(interaction, "Only staff assigned to this ticket type can claim it.")
        me = interaction.user.id
        if t["claimed_by"] not in (None, me) and not perms.is_management(interaction.user):
            return await answer(interaction, f"<@{t['claimed_by']}> has already claimed this ticket.")
        t["claimed_by"] = None if t["claimed_by"] == me else me
        save(data)
    text = f"{interaction.user.mention} has claimed this ticket and will be assisting you." if t["claimed_by"] \
        else f"{interaction.user.mention} is no longer handling this ticket. Another member of the team will assist you shortly."
    await interaction.response.send_message(embed=style.embed(None, text, section=SECTION))


# ---------------------------------------------------------------- buttons (ids carry the ticket, so they survive restarts)
class OpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:open:(?P<type>[a-z0-9-]+)"):
    def __init__(self, type_id: str, t: dict | None = None):
        t = t or {}
        super().__init__(discord.ui.Button(label=t.get("name", "Open")[:80],
                                           style=discord.ButtonStyle.secondary, custom_id=f"ticket:open:{type_id}"))
        self.type_id = type_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["type"])

    async def callback(self, interaction: discord.Interaction):
        await begin(interaction, self.type_id)


class StartButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:start"):
    """the one Open Ticket button. Asks what it's about first, if there's more than one type."""

    def __init__(self, disabled: bool = False):
        super().__init__(discord.ui.Button(label="Open Ticket", style=discord.ButtonStyle.success,
                                           custom_id="ticket:start", disabled=disabled))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        types = settings.get("tickets")["types"]
        if len(types) == 1:
            return await begin(interaction, types[0]["id"])
        try:
            check_can_open(interaction.user, types[0]["id"], load())
        except TicketError as e:
            return await answer(interaction, str(e))
        view = discord.ui.View(timeout=None)
        view.add_item(TypePicker(types))
        await interaction.response.send_message("Please select the category that best describes your enquiry.", view=view, ephemeral=True)


class TypePicker(discord.ui.DynamicItem[discord.ui.Select], template=r"ticket:pick"):
    def __init__(self, types: list[dict] | None = None):
        options = [discord.SelectOption(label=t["name"], value=t["id"],
                                        description=t["description"] or None) for t in types or []]
        super().__init__(discord.ui.Select(placeholder="Select a category", custom_id="ticket:pick",
                                           options=options or [discord.SelectOption(label="-", value="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await begin(interaction, (interaction.data.get("values") or [""])[0])
        if interaction.message.flags.ephemeral:
            return  # the private list from Open Ticket, not a panel
        try:
            await interaction.message.edit(view=panel_view())  # clears their pick, so it can be picked again
        except (discord.HTTPException, ValueError):
            pass


class TicketButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:(?P<what>close|claim|yes|no):(?P<num>\d+)"):
    LOOKS = {"close": ("Close", discord.ButtonStyle.danger), "claim": ("Claim", discord.ButtonStyle.success),
             "yes": ("Yes, close it", discord.ButtonStyle.success), "no": ("No, keep it open", discord.ButtonStyle.secondary)}

    def __init__(self, what: str, num: int):
        label, look = self.LOOKS[what]
        super().__init__(discord.ui.Button(label=label, style=look, custom_id=f"ticket:{what}:{num}"))
        self.what, self.num = what, str(num)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["what"], int(match["num"]))

    async def callback(self, interaction: discord.Interaction):
        if self.what == "claim":
            return await claim(interaction, self.num)
        t = load()["items"].get(self.num)
        if not t or t["status"] != "open":
            return await answer(interaction, "This ticket is not open.")
        if self.what == "close":
            if not can_close(interaction.user, t):
                return await answer(interaction, "Only staff can close this ticket.")
            return await ask_reason(interaction, self.num, t)
        if interaction.user.id != t["opener_id"]:
            return await answer(interaction, "Only the ticket creator can respond to this request.")
        if self.what == "yes":
            return await close_from(interaction, self.num, t.get("close_reason") or "The ticket creator confirmed that their enquiry has been resolved.")
        await interaction.response.edit_message(view=None)
        await interaction.followup.send(f"{interaction.user.mention} still requires assistance, so this ticket will remain open.")


class RateButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:rate:(?P<num>\d+):(?P<stars>[1-5])"):
    def __init__(self, num: int, stars: int):
        super().__init__(discord.ui.Button(label=str(stars), style=discord.ButtonStyle.secondary,
                                           custom_id=f"ticket:rate:{num}:{stars}"))
        self.num, self.stars = str(num), stars

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["num"]), int(match["stars"]))

    async def callback(self, interaction: discord.Interaction):
        async with lock:
            data = load()
            t = data["items"].get(self.num)
            if not t or t["opener_id"] != interaction.user.id:
                return await answer(interaction, "Only the ticket creator can rate this ticket.")
            t["rating"] = self.stars
            save(data)
        await interaction.response.edit_message(view=None)
        await interaction.followup.send(f"Thank you for your feedback. You rated ticket #{self.num} {self.stars} out of 5.")
        e = style.embed(f"Ticket #{self.num} rated {self.stars}/5", section=SECTION, log=True)
        e.add_field(name="By", value=interaction.user.mention)
        e.add_field(name="Claimed by", value=f"<@{t['claimed_by']}>" if t["claimed_by"] else "Nobody")
        await log(interaction.client, e)


def ticket_view(num: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(TicketButton("close", num))
    view.add_item(TicketButton("claim", num))
    return view


def panel_view() -> discord.ui.View:
    config, view = settings.get("tickets"), discord.ui.View(timeout=None)
    closed = config["status"] == "closed"
    if config["panel_layout"] == "single":
        view.add_item(StartButton(closed))
    elif config["panel_layout"] == "dropdown":
        picker = TypePicker(config["types"])
        picker.item.disabled = closed
        view.add_item(picker)
    else:
        for t in config["types"]:
            button = OpenButton(t["id"], t)
            button.item.disabled = closed
            view.add_item(button)
    return view


def panel_message() -> tuple[discord.Embed, list[discord.File]]:
    config = settings.get("tickets")
    look, about = STATUSES[config["status"]]
    e = style.embed(config["panel_title"][:250] or None, config["panel_text"][:3500] or None)
    e.add_field(name="Ticket status", value=f"{look}\n{about}", inline=False)
    picture, files = config["panel_image"], []
    if picture.startswith("https://"):
        e.set_image(url=picture)
    elif picture:
        folder = Path("web").resolve()
        file = Path(picture).resolve()
        # only pictures from the web folder, so this can't be used to post the bot's private files
        if file.is_relative_to(folder) and file.suffix.lower() in IMAGES and file.is_file():
            files.append(discord.File(file, f"panel{file.suffix.lower()}"))
            e.set_image(url=f"attachment://panel{file.suffix.lower()}")
        else:
            print(f"[tickets] the panel picture '{picture}' isn't a picture in the web folder, so it's left out")
    return e, files


async def post_panel(channel: discord.abc.Messageable):
    e, files = panel_message()
    message = await channel.send(embed=e, files=files, view=panel_view())
    async with lock:
        data = load()
        data["panels"].append({"channel_id": channel.id, "message_id": message.id})
        save(data)


async def refresh_panels(client) -> int:
    """update every panel already posted. Returns how many there are."""
    updated, gone = 0, []
    for p in load()["panels"]:
        channel = client.get_channel(p["channel_id"])
        if channel is None:
            gone.append(p)
            continue
        e, files = panel_message()
        try:
            await channel.get_partial_message(p["message_id"]).edit(embed=e, attachments=files, view=panel_view())
            updated += 1
        except discord.NotFound:
            gone.append(p)  # someone deleted it
        except discord.HTTPException as err:
            print(f"[tickets] couldn't update the panel in {channel}: {err}")
    if gone:
        async with lock:
            data = load()
            data["panels"] = [p for p in data["panels"] if p not in gone]
            save(data)
    return updated


def problems(bot) -> list[str]:
    """shown in /system status and on the dashboard"""
    out = []
    if not settings.get("tickets")["log_channel_id"]:
        out.append("Tickets have no log channel, so transcripts are only on the dashboard")
    if not bot.intents.message_content:
        out.append("Message Content intent is off, so ticket transcripts will be blank")
    return out


# ---------------------------------------------------------------- the cog
async def type_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=t["name"], value=t["id"]) for t in settings.get("tickets")["types"]
            if current.lower() in t["name"].lower()]


async def reason_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=r, value=r) for r in settings.get("tickets")["close_reasons"] if current.lower() in r.lower()]


async def tag_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=n, value=n) for n in settings.get("tickets")["tags"] if current.lower() in n][:25]


@app_commands.guild_only()
class Tickets(commands.GroupCog, group_name="ticket", group_description="Support tickets"):
    ITEMS = (StartButton, OpenButton, TypePicker, TicketButton, RateButton)

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        data = load()
        for t in data["items"].values():
            if t["status"] == "closing":  # the bot stopped halfway through
                t["status"] = "open"
        save(data)
        self.bot.add_dynamic_items(*self.ITEMS)
        self.autoclose.start()

    async def cog_unload(self):
        self.autoclose.cancel()
        self.bot.remove_dynamic_items(*self.ITEMS)

    async def here(self, interaction: discord.Interaction, staff: bool = True) -> tuple[str, dict]:
        """the ticket this command was used in"""
        num, t = by_channel(load(), interaction.channel_id)
        if not t:
            raise app_commands.AppCommandError("This command can only be used inside a ticket.")
        if staff and not handles(interaction.user, t["type"]):
            raise app_commands.AppCommandError("Only staff assigned to this ticket type can use this command.")
        return num, t

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        """someone deleted a ticket's channel by hand"""
        async with lock:
            data = load()
            num, t = by_channel(data, channel.id)
            if not t or t["status"] != "open":
                return
            t.update(status="closed", closed_at=int(time.time()), closed_by="Unknown", reason="The channel was deleted")
            save(data)
        await log(self.bot, style.embed(f"Ticket #{num} closed | {t['type_name']}",
                                        "Its channel was deleted by hand, so there's no transcript.",
                                        colour=style.RED, section=SECTION, log=True))

    @tasks.loop(minutes=15)
    async def autoclose(self):
        hours = settings.get("tickets")["autoclose_hours"]
        if not hours:
            return
        for num, t in load()["items"].items():
            channel = self.bot.get_channel(t["channel_id"])
            if t["status"] != "open" or channel is None:
                continue
            try:
                await self.check_quiet(num, t, channel, hours)
            except Exception as e:  # one bad ticket, or an error ending the loop, shouldn't stop the rest
                print(f"[tickets] autoclose for {num}: {type(e).__name__}: {e}")
                if not isinstance(e, (discord.HTTPException, TicketError)):
                    traceback.print_exception(e)

    async def check_quiet(self, num: str, t: dict, channel: discord.TextChannel, hours: int):
        last = None
        async for m in channel.history(limit=50):
            if not m.author.bot:
                last = m
                break
        if last is None or last.author.id == t["opener_id"]:
            return  # they're waiting on staff
        now = time.time()
        warned = t.get("warned_at")
        notice = min(WARNING, hours * 1800)
        if warned and warned > last.created_at.timestamp():
            if now - warned >= notice:
                await close_ticket(self.bot, num, str(self.bot.user), "No response was received from the ticket creator.")
            return
        if now - last.created_at.timestamp() < hours * 3600 - notice:
            return
        await channel.send(f"<@{t['opener_id']}>, do you still require assistance? If we do not receive a response, "
                           f"this ticket will be closed <t:{int(now + notice)}:R>.")
        async with lock:
            data = load()
            data["items"][num]["warned_at"] = int(now)
            save(data)

    @autoclose.before_loop
    async def before_autoclose(self):
        await self.bot.wait_until_ready()
        if any(g.unavailable for g in self.bot.guilds):
            return
        async with lock:  # channels deleted by hand while the bot was off
            data = load()
            for t in data["items"].values():
                if t["status"] == "open" and self.bot.get_channel(t["channel_id"]) is None:
                    t.update(status="closed", closed_at=int(time.time()), closed_by="Unknown", reason="The channel was deleted")
            save(data)

    # ---------------- commands
    @app_commands.command(name="panel", description="Post the message people open tickets from")
    @app_commands.describe(channel="Where to post it (here if left blank)")
    @perms.management_only()
    async def panel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        channel = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)
        try:
            await post_panel(channel)
        except discord.HTTPException as e:
            return await answer(interaction, f"I couldn't post there. Check my permissions there. ({e.text or e})")
        await answer(interaction, f"Posted in {channel.mention}.")

    @app_commands.command(name="status", description="Show on the panel whether tickets are open, busy or closed")
    @app_commands.describe(status="Closed stops new tickets. Ones already open carry on")
    @app_commands.choices(status=[
        app_commands.Choice(name="Green: open", value="open"),
        app_commands.Choice(name="Amber: busy, replies may be slow", value="busy"),
        app_commands.Choice(name="Red: closed", value="closed"),
    ])
    @perms.management_only()
    async def status(self, interaction: discord.Interaction, status: app_commands.Choice[str]):
        await interaction.response.defer(ephemeral=True)
        settings.update("tickets", {"status": status.value})
        updated = await refresh_panels(self.bot)
        look, about = STATUSES[status.value]
        await answer(interaction, f"Ticket status: {look}. " + (
            "The panel has been updated." if updated else "There's no panel to update yet. Post one with `/ticket panel`."))
        e = style.embed("Ticket status changed", f"{look}\n{about}", section=SECTION, log=True)
        e.add_field(name="By", value=interaction.user.mention)
        await log(self.bot, e)

    @app_commands.command(name="new", description="Open a ticket")
    @app_commands.describe(about="What it's about")
    @app_commands.autocomplete(about=type_choices)
    async def new(self, interaction: discord.Interaction, about: str):
        await begin(interaction, about)

    @app_commands.command(name="close", description="Close this ticket")
    @app_commands.describe(reason="Pick one or write your own. It is sent to the ticket creator")
    @app_commands.autocomplete(reason=reason_choices)
    async def close(self, interaction: discord.Interaction, reason: app_commands.Range[str, 1, 500] = ""):
        num, t = await self.here(interaction, staff=False)
        if not can_close(interaction.user, t):
            return await answer(interaction, "Only staff can close this ticket.")
        await close_from(interaction, num, reason)

    @app_commands.command(name="closerequest", description="Ask the member if this ticket can be closed")
    @app_commands.describe(reason="Pick one or write your own. It becomes the close reason if they agree")
    @app_commands.autocomplete(reason=reason_choices)
    async def closerequest(self, interaction: discord.Interaction, reason: app_commands.Range[str, 1, 500] = ""):
        num, t = await self.here(interaction)
        async with lock:
            data = load()
            data["items"][num]["close_reason"] = reason
            save(data)
        e = style.embed("Close request", f"{interaction.user.mention} has requested to close this ticket. "
                        "Please confirm whether your enquiry has been resolved.", section=SECTION)
        if reason:
            e.add_field(name="Reason", value=reason, inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(TicketButton("yes", int(num)))
        view.add_item(TicketButton("no", int(num)))
        await interaction.response.send_message(
            f"<@{t['opener_id']}>", embed=e,
            view=view, allowed_mentions=discord.AllowedMentions(users=True))

    @app_commands.command(name="claim", description="Look after this ticket, or hand it back")
    async def claim_command(self, interaction: discord.Interaction):
        num, _ = await self.here(interaction)
        await claim(interaction, num)

    @app_commands.command(name="add", description="Let someone into this ticket")
    async def add(self, interaction: discord.Interaction, member: discord.Member):
        await self.here(interaction)
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True,
                                                  attach_files=True, reason=f"Added to the ticket by {interaction.user}")
        await interaction.response.send_message(f"{member.mention} has been added to this ticket.")

    @app_commands.command(name="remove", description="Take someone out of this ticket")
    async def remove(self, interaction: discord.Interaction, member: discord.Member):
        _, t = await self.here(interaction)
        if member.id == t["opener_id"] or member.id == self.bot.user.id:
            return await answer(interaction, "This member cannot be removed. Please close the ticket instead.")
        await interaction.channel.set_permissions(member, overwrite=None, reason=f"Removed from the ticket by {interaction.user}")
        await interaction.response.send_message(f"{member.mention} has been removed from this ticket.")

    @app_commands.command(name="rename", description="Rename this ticket's channel")
    async def rename(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 80]):
        num, _ = await self.here(interaction)
        await interaction.response.defer(ephemeral=True)
        # Discord only allows two renames every 10 minutes, and discord.py would sit and wait
        try:
            await asyncio.wait_for(interaction.channel.edit(name=f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}-{num}"), 10)
        except asyncio.TimeoutError:
            return await answer(interaction, "Discord limits channels to two renames every 10 minutes. Please try again later.")
        await answer(interaction, "The ticket has been renamed.")

    @app_commands.command(name="transfer", description="Change what kind of ticket this is, and who handles it")
    @app_commands.describe(to="The new type")
    @app_commands.autocomplete(to=type_choices)
    async def transfer(self, interaction: discord.Interaction, to: str):
        num, t = await self.here(interaction)
        new = get_type(to)
        if new is None:
            return await answer(interaction, "Please select a ticket type from the list.")
        await interaction.response.defer()
        channel, guild = interaction.channel, interaction.guild
        opener = guild.get_member(t["opener_id"]) or discord.Object(t["opener_id"], type=discord.Member)
        access = overwrites(guild, opener, to)
        for who, perm in channel.overwrites.items():  # keep people who were added by hand
            if isinstance(who, discord.Member) or getattr(who, "type", None) is discord.Member:
                if who.id not in {x.id for x in access}:
                    access[who] = perm
        await channel.edit(overwrites=access, category=category_for(guild, new) or channel.category,
                           topic=f"{new['name']} | opened by {t['opener_name']} ({t['opener_id']})")
        async with lock:
            data = load()
            data["items"][num].update(type=to, type_name=new["name"], claimed_by=None)
            save(data)
        own = {int(r) for r in new["staff_role_ids"]} or perms.mod_roles()
        pings = " ".join(f"<@&{r}>" for r in own if guild.get_role(r))
        await interaction.followup.send(f"{pings} This ticket has been transferred to **{new['name']}**. A member of the team will assist you shortly.".strip(),
                                        allowed_mentions=discord.AllowedMentions(roles=True))

    @app_commands.command(name="list", description="Every open ticket you handle")
    async def list(self, interaction: discord.Interaction):
        mine = [(n, t) for n, t in load()["items"].items() if t["status"] != "closed" and handles(interaction.user, t["type"])]
        lines = [f"**#{n}** <#{t['channel_id']}> {t['type_name']}, <@{t['opener_id']}>, <t:{t['opened_at']}:R>"
                 + (f", claimed by <@{t['claimed_by']}>" if t["claimed_by"] else "") for n, t in mine]
        await interaction.response.send_message(embed=style.embed(
            "Open tickets", "\n".join(lines[:25]) or "There are no open tickets.", section=SECTION, note=f"{len(lines)} open"), ephemeral=True)

    @app_commands.command(name="block", description="Stop someone opening tickets")
    @perms.mod_only()
    async def block(self, interaction: discord.Interaction, member: discord.User):
        await self.set_blocked(interaction, member, True)

    @app_commands.command(name="unblock", description="Let someone open tickets again")
    @perms.mod_only()
    async def unblock(self, interaction: discord.Interaction, member: discord.User):
        await self.set_blocked(interaction, member, False)

    async def set_blocked(self, interaction, member, blocked: bool):
        async with lock:
            data = load()
            data["blocked"] = [i for i in data["blocked"] if i != member.id] + ([member.id] if blocked else [])
            save(data)
        await answer(interaction, f"{member.mention} {'can no longer' if blocked else 'can now'} open tickets.")
        e = style.embed(f"Tickets {'blocked' if blocked else 'unblocked'}", colour=style.RED if blocked else style.SUCCESS,
                        section=SECTION, log=True)
        e.add_field(name="Member", value=f"{member.mention} (`{member.id}`)")
        e.add_field(name="By", value=interaction.user.mention)
        await log(self.bot, e)


class Tags(commands.Cog):
    @app_commands.command(name="tags", description="Post a saved reply in this ticket")
    @app_commands.describe(name="Which reply, like greeting")
    @app_commands.autocomplete(name=tag_choices)
    @app_commands.guild_only()
    async def tags(self, interaction: discord.Interaction, name: str):
        num, t = by_channel(load(), interaction.channel_id)
        if not t:
            return await answer(interaction, "This command can only be used inside a ticket.")
        if not handles(interaction.user, t["type"]):
            return await answer(interaction, "Only staff assigned to this ticket type can use this command.")
        text = settings.get("tickets")["tags"].get(name.strip().lower())
        if not text:
            return await answer(interaction, "There is no saved reply with that name. Please select one from the list.")
        text = text.replace("{user}", f"<@{t['opener_id']}>").replace("{staff}", interaction.user.display_name)
        await interaction.response.send_message(text[:2000], allowed_mentions=discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(t["opener_id"])]))


async def setup(bot: commands.Bot):
    await bot.add_cog(Tags())
    await bot.add_cog(Tickets(bot))
