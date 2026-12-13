"""
Leave of absence.

/loa request    staff: fill in when you're away and why. It goes to LOA_CHANNEL_ID with
                Approve and Deny buttons for Management.
/loa end        staff: come back early from your leave
/loa list       staff: who's away now and who's booked off soon

When leave is approved the staff member gets a DM. If LOA_ROLE_ID is set they get that role
on the day their leave starts, and it comes off by itself the day after it ends.
Saved in loa_data.json.
"""
import asyncio
import traceback
from datetime import date as Date

import discord
from discord import app_commands
from discord.ext import commands, tasks

import jsonfile
import perms
from dates import parse_date, today
import settings

CHANNEL_ID = settings.number("LOA_CHANNEL_ID")
ROLE_ID = settings.number("LOA_ROLE_ID")
DATA_FILE = "loa_data.json"
MAX_DAYS = 90
FOOTER = "The Farmers Oak | Leave"

COLOURS = {
    "pending": discord.Colour(0xD69628),
    "approved": discord.Colour(0x3B8C4A),
    "denied": discord.Colour(0xBE3C32),
    "ended": discord.Colour.light_grey(),
}
STATUS_TEXT = {"pending": "Waiting for Management", "approved": "Approved", "denied": "Denied", "ended": "Ended"}

lock = asyncio.Lock()


def load():
    return jsonfile.load(DATA_FILE, {"next": 1, "items": {}})


def nice(day: str) -> str:
    d = Date.fromisoformat(day)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b %Y')}"


def leave_embed(num: int, r: dict) -> discord.Embed:
    days = (Date.fromisoformat(r["end"]) - Date.fromisoformat(r["start"])).days + 1
    e = discord.Embed(title=f"Leave request #{num}", colour=COLOURS[r["status"]])
    e.add_field(name="Who", value=f"<@{r['user_id']}>")
    e.add_field(name="Away", value=f"{nice(r['start'])} to {nice(r['end'])} ({days} day{'s' if days != 1 else ''})")
    e.add_field(name="Reason", value=r["reason"] or "Not given", inline=False)
    status = STATUS_TEXT[r["status"]]
    if r.get("decided_by"):
        status += f" by <@{r['decided_by']}>"
    if r.get("note"):
        status += f"\n{r['note']}"
    e.add_field(name="Status", value=status, inline=False)
    e.set_footer(text=FOOTER)
    return e


def decision_view(num: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(DecideButton(num, "approve"))
    view.add_item(DecideButton(num, "deny"))
    return view


async def update_post(client, num: int, r: dict):
    """redraw the request in the leave channel (buttons go once it's decided)"""
    try:
        channel = client.get_channel(r["channel_id"]) or await client.fetch_channel(r["channel_id"])
        message = await channel.fetch_message(r["message_id"])
        view = decision_view(num) if r["status"] == "pending" else None
        await message.edit(embed=leave_embed(num, r), view=view)
    except discord.HTTPException:
        pass


async def tell(client, user_id: int, text: str):
    try:
        user = client.get_user(user_id) or await client.fetch_user(user_id)
        await user.send(text)
    except discord.HTTPException:
        pass


async def set_role(client, r: dict, on: bool) -> bool:
    """give or take the LOA role, if one is set up. False only if Discord refused, so it's worth trying again."""
    if not ROLE_ID:
        return True
    guild = client.get_guild(r["guild_id"])
    member = guild and guild.get_member(r["user_id"])
    role = guild and guild.get_role(ROLE_ID)
    if not member or not role:
        return True  # they've left the server, or there's no LOA role: nothing to retry
    try:
        if on:
            await member.add_roles(role, reason="Leave of absence started")
        else:
            await member.remove_roles(role, reason="Leave of absence over")
        return True
    except discord.HTTPException as e:
        print(f"[leave] couldn't change the LOA role for {member}: {e}")
        return False


async def decide(interaction: discord.Interaction, num: int, approve: bool, note: str = ""):
    async with lock:
        data = load()
        r = data["items"].get(str(num))
        if not r or r["status"] != "pending":
            await interaction.response.send_message("Someone has already dealt with this one.", ephemeral=True)
            return
        r["status"] = "approved" if approve else "denied"
        r["decided_by"] = interaction.user.id
        r["note"] = note.strip()[:300]
        starts_now = approve and r["start"] <= today().isoformat()
        r["role_given"] = starts_now and bool(ROLE_ID)
        jsonfile.save(DATA_FILE, data)

    await interaction.response.edit_message(embed=leave_embed(num, r), view=None)
    when = f"{nice(r['start'])} to {nice(r['end'])}"
    if approve:
        if starts_now:
            await set_role(interaction.client, r, True)
        await tell(interaction.client, r["user_id"],
                   f"Your leave from {when} has been approved. Enjoy the time off."
                   + (f"\n\n{r['note']}" if r["note"] else ""))
    else:
        await tell(interaction.client, r["user_id"],
                   f"Your leave request for {when} wasn't approved."
                   + (f"\n\n{r['note']}" if r["note"] else "\n\nHave a word with Management if you've got questions."))


class DenyForm(discord.ui.Modal, title="Deny leave"):
    reason = discord.ui.TextInput(label="Reason (they'll see this)", style=discord.TextStyle.paragraph,
                                  required=False, max_length=300)

    def __init__(self, num: int):
        super().__init__()
        self.num = num

    async def on_submit(self, interaction: discord.Interaction):
        await decide(interaction, self.num, False, self.reason.value)


class DecideButton(discord.ui.DynamicItem[discord.ui.Button], template=r"loa:(?P<action>approve|deny):(?P<num>\d+)"):
    def __init__(self, num: int, action: str):
        label, style = ("Approve", discord.ButtonStyle.success) if action == "approve" else ("Deny", discord.ButtonStyle.danger)
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"loa:{action}:{num}"))
        self.num, self.action = num, action

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["num"]), match["action"])

    async def callback(self, interaction: discord.Interaction):
        if not perms.is_management(interaction.user):
            await interaction.response.send_message("Only Management can approve or deny leave.", ephemeral=True)
            return
        if self.action == "approve":
            await decide(interaction, self.num, True)
        else:
            await interaction.response.send_modal(DenyForm(self.num))


class RequestForm(discord.ui.Modal, title="Request leave"):
    start = discord.ui.TextInput(label="First day away", placeholder="today, 24/12 or 2026-12-24", max_length=20)
    end = discord.ui.TextInput(label="Last day away", placeholder="31/12", max_length=20)
    reason = discord.ui.TextInput(label="Reason", style=discord.TextStyle.paragraph, max_length=500,
                                  placeholder="Exams, holiday, need a break... whatever you're happy to share")

    async def on_submit(self, interaction: discord.Interaction):
        start, end = parse_date(self.start.value), parse_date(self.end.value)
        problem = None
        if not start or not end:
            problem = "I couldn't read one of those dates. Try something like `24/12` or `2026-12-24`."
        elif start < today():
            problem = "Your leave can't start in the past."
        elif end < start:
            problem = "The last day is before the first day."
        elif (end - start).days + 1 > MAX_DAYS:
            problem = f"Leave can be up to {MAX_DAYS} days. For anything longer, talk to Management."
        channel = interaction.client.get_channel(CHANNEL_ID)
        if not problem and channel is None:
            problem = "Leave requests aren't set up yet. Let Management know."
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return

        async with lock:
            data = load()
            for r in data["items"].values():
                if r["user_id"] == interaction.user.id and r["status"] in ("pending", "approved") \
                        and r["end"] >= today().isoformat():
                    await interaction.response.send_message(
                        "You've already got leave waiting or booked. Use `/loa end` first if you want to change it.",
                        ephemeral=True)
                    return
            num = data["next"]
            data["next"] += 1
            r = {
                "user_id": interaction.user.id, "guild_id": interaction.guild_id,
                "start": start.isoformat(), "end": end.isoformat(),
                "reason": self.reason.value.strip(), "status": "pending",
                "channel_id": channel.id, "message_id": None, "role_given": False,
            }
            message = await channel.send(embed=leave_embed(num, r), view=decision_view(num))
            r["message_id"] = message.id
            data["items"][str(num)] = r
            jsonfile.save(DATA_FILE, data)

        await interaction.response.send_message(
            "Sent. Management will have a look and I'll DM you when it's decided.", ephemeral=True)


class Leave(commands.GroupCog, group_name="loa", group_description="Leave of absence"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(DecideButton)
        self.roles.start()

    async def cog_unload(self):
        self.roles.cancel()
        self.bot.remove_dynamic_items(DecideButton)

    @tasks.loop(minutes=30)
    async def roles(self):
        """put the LOA role on when leave starts, take it off when it's over"""
        try:
            await self.update_roles()
        except Exception as e:  # an error escaping a loop stops it for good, so log it and try again next time
            print(f"[leave] updating LOA roles failed, trying again in 30 minutes: {type(e).__name__}: {e}")
            traceback.print_exception(e)

    async def update_roles(self):
        now = today().isoformat()
        changes = []
        async with lock:
            data = load()
            for num, r in data["items"].items():
                if r["status"] != "approved":
                    continue
                if r["end"] < now:
                    r["status"] = "ended"
                    changes.append((num, r, False))
                elif r["start"] <= now and ROLE_ID and not r.get("role_given"):
                    r["role_given"] = True
                    changes.append((num, r, True))
            if changes:
                jsonfile.save(DATA_FILE, data)
        failed = []
        for num, r, on in changes:
            if not await set_role(self.bot, r, on) and on:
                failed.append(num)
            if not on:
                await update_post(self.bot, int(num), r)
                await tell(self.bot, r["user_id"], "Your leave is over, welcome back to The Farmers Oak.")
        if failed:  # Discord refused the role: mark it not given, so the next run tries again
            async with lock:
                data = load()
                for num in failed:
                    if num in data["items"]:
                        data["items"][num]["role_given"] = False
                jsonfile.save(DATA_FILE, data)

    @roles.before_loop
    async def before_roles(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="request", description="Ask Management for time off")
    @perms.staff_only()
    async def request(self, interaction: discord.Interaction):
        await interaction.response.send_modal(RequestForm())

    @app_commands.command(name="end", description="Come back early, or cancel leave you've asked for")
    @perms.staff_only()
    async def end(self, interaction: discord.Interaction):
        async with lock:
            data = load()
            found = next(((num, r) for num, r in data["items"].items()
                          if r["user_id"] == interaction.user.id and r["status"] in ("pending", "approved")), None)
            if not found:
                await interaction.response.send_message("You're not on leave and haven't asked for any.", ephemeral=True)
                return
            num, r = found
            started = r["status"] == "approved" and r["start"] <= today().isoformat()
            if started:
                r["note"] = f"Came back early on {nice(today().isoformat())}."
            elif r["status"] == "pending":
                r["note"] = "Cancelled before it was decided."
            else:
                r["note"] = "Cancelled before it started."
            r["status"] = "ended"
            jsonfile.save(DATA_FILE, data)
        await set_role(self.bot, r, False)
        await update_post(self.bot, int(num), r)
        await interaction.response.send_message(
            "Welcome back, your leave is over." if started else "Done, that leave is cancelled.", ephemeral=True)

    @app_commands.command(name="list", description="See who's away now and who's off soon")
    @perms.staff_only()
    async def list_(self, interaction: discord.Interaction):
        now = today().isoformat()
        away, soon, waiting = [], [], []
        for num, r in sorted(load()["items"].items(), key=lambda kv: kv[1]["start"]):
            line = f"<@{r['user_id']}>  {nice(r['start'])} to {nice(r['end'])}"
            if r["status"] == "approved" and r["start"] <= now <= r["end"]:
                away.append(line)
            elif r["status"] == "approved" and r["start"] > now:
                soon.append(line)
            elif r["status"] == "pending":
                waiting.append(f"{line}  (#{num})")
        e = discord.Embed(title="Leave of absence", colour=discord.Colour(0x355E3B))
        e.add_field(name="Away now", value="\n".join(away)[:1024] or "Nobody", inline=False)
        e.add_field(name="Coming up", value="\n".join(soon)[:1024] or "Nothing booked", inline=False)
        if perms.is_management(interaction.user):
            e.add_field(name="Waiting for a decision", value="\n".join(waiting)[:1024] or "None", inline=False)
        e.set_footer(text=FOOTER)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leave(bot))
