"""
HR: promotions, infractions and staff profiles.

/staff promote <member> <role>     Management: give a role (optionally take one away and set their
                                   Roblox group rank), DM them, announce it and log it
/staff demote <member> <role>      Management: take a role away (optionally give a lower one and set
                                   their Roblox group rank), DM them and log it
/staff profile [member]            staff: rank, roles, Roblox account, leave, promotions and infractions
/staff roblox <member> <username>  Management: link someone's Roblox account by hand. Not needed for
                                   anyone verified with Bloxlink, if BLOXLINK_API_KEY is set.

/infraction give <member> <type>   Management: warning, strike, demotion or termination, with a case
                                   number. The staff member gets a DM with an Appeal button.
/infraction revoke <case>          Management: take an infraction back
/infraction view <case>            Management, or the person it was given to

Appeals go to HR_LOG_CHANNEL_ID with Accept and Deny buttons for Management. Accepting one
revokes the infraction. Everything is logged in HR_LOG_CHANNEL_ID and saved in hr_data.json.
Infractions, promotions and demotions also go on the website's staff portal (see portalsync.py).

Roblox group ranking: set ROBLOX_GROUP_ID, and give ROBLOX_API_KEY the group:read and group:write
permissions. The key's owner has to outrank any role the bot gives out.
"""
import asyncio
import os
import time

import discord
from discord import app_commands
from discord.ext import commands

import jsonfile
import perms
import portal
import roblox
import settings

LOG_CHANNEL_ID = settings.number("HR_LOG_CHANNEL_ID")
PROMOTIONS_CHANNEL_ID = settings.number("PROMOTIONS_CHANNEL_ID")
GROUP_ID = settings.text("ROBLOX_GROUP_ID")
DATA_FILE = "hr_data.json"
COLOUR = discord.Colour(0x355E3B)
FOOTER = "The Farmers Oak | HR"

INFRACTION_TYPES = ["Warning", "Strike", "Demotion", "Termination"]

lock = asyncio.Lock()


def load():
    return jsonfile.load(DATA_FILE, {"next_case": 1, "infractions": {}, "promotions": [], "roblox": {}})


def embed(title: str, description: str | None = None) -> discord.Embed:
    e = discord.Embed(title=title, description=description, colour=COLOUR)
    e.set_footer(text=FOOTER)
    return e


def short_date(ts: float) -> str:
    return f"<t:{int(ts)}:d>"


# ---------------------------------------------------------------- checks on who and what
def role_problem(interaction: discord.Interaction, role: discord.Role) -> str | None:
    """None if this person and the bot are both allowed to hand out this role"""
    if role.is_default() or role.managed:
        return f"{role.mention} can't be given out like that."
    if role >= interaction.guild.me.top_role:
        return f"{role.mention} is above my highest role, so I can't give or take it. Move my role higher in Server Settings."
    if not perms.is_admin(interaction.user) and role >= interaction.user.top_role:
        return f"{role.mention} is at or above your highest role, so you can't give or take it."
    return None


def target_problem(interaction: discord.Interaction, member: discord.Member) -> str | None:
    if member.id == interaction.user.id:
        return "You can't do that to yourself."
    if member.bot:
        return "That's a bot."
    if not perms.is_admin(interaction.user) and member.top_role >= interaction.user.top_role:
        return f"{member.mention} is at or above your rank, so you can't do that to them."
    return None


# ---------------------------------------------------------------- Roblox group ranking
class RobloxGroup:
    BASE = "https://apis.roblox.com/cloud/v2/groups"

    def __init__(self):
        self.cached_roles: list[dict] = []
        self.cached_at = 0.0

    @property
    def enabled(self) -> bool:
        return bool(GROUP_ID and roblox.API_KEY)

    async def roles(self) -> list[dict]:
        """the group's roles, lowest first. Cached for 5 minutes."""
        if self.cached_roles and time.monotonic() - self.cached_at < 300:
            return self.cached_roles
        roles, token = [], None
        while True:
            params = {"maxPageSize": "20"}
            if token:
                params["pageToken"] = token
            data = await roblox.request("GET", f"{self.BASE}/{GROUP_ID}/roles", params=params)
            roles += data.get("groupRoles", [])
            token = data.get("nextPageToken")
            if not token:
                break
        roles.sort(key=lambda r: r.get("rank", 0))
        self.cached_roles, self.cached_at = roles, time.monotonic()
        return roles

    async def set_rank(self, user_id: int, role_id: str) -> str:
        """put someone on one group role, taking their old one away. Returns the role's name."""
        data = await roblox.request("GET", f"{self.BASE}/{GROUP_ID}/memberships",
                                    params={"filter": f"user == 'users/{user_id}'", "maxPageSize": "10"})
        memberships = data.get("groupMemberships", [])
        if not memberships:
            raise roblox.RobloxError("They aren't in the Roblox group.")
        m = memberships[0]
        current = set(m.get("roles") or ([m["role"]] if m.get("role") else []))
        new_path = f"groups/{GROUP_ID}/roles/{role_id}"
        await roblox.request("POST", f"{self.BASE}/{GROUP_ID}/memberships/{user_id}:assignRole", json={"role": new_path})
        for old in current - {new_path}:
            try:
                await roblox.request("POST", f"{self.BASE}/{GROUP_ID}/memberships/{user_id}:unassignRole",
                                     json={"role": old})
            except roblox.RobloxError as e:
                print(f"[hr] couldn't take Roblox role {old} off {user_id}: {e}")
        return next((r.get("displayName") for r in await self.roles() if str(r.get("id")) == str(role_id)), role_id)

    async def remove_member(self, user_id: int):
        """remove someone from the group, leaving them as a guest."""
        data = await roblox.request("GET", f"{self.BASE}/{GROUP_ID}/memberships",
                                    params={"filter": f"user == 'users/{user_id}'", "maxPageSize": "10"})
        memberships = data.get("groupMemberships", [])
        if not memberships:
            raise roblox.RobloxError("They aren't in the Roblox group.")
        membership_path = memberships[0].get("path")
        if not membership_path or not membership_path.startswith(f"groups/{GROUP_ID}/memberships/"):
            raise roblox.RobloxError("Roblox didn't return a usable group membership ID.")
        membership_id = membership_path.rsplit("/", 1)[-1]
        await roblox.request("DELETE", f"{self.BASE}/{GROUP_ID}/memberships/{membership_id}")


group = RobloxGroup()


async def rank_choices(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """the dropdown of group roles for the roblox_rank option"""
    if not group.enabled:
        return []
    try:
        roles = await group.roles()
    except roblox.ERRORS:
        return []
    out = []
    for r in roles:
        if r.get("rank", 0) in (0, 255):
            continue  # guests and the owner can't be given out
        label = f"{r.get('displayName')} (rank {r.get('rank')})"
        if current.lower() in label.lower():
            out.append(app_commands.Choice(name=label[:100], value=str(r.get("id"))))
    return out[:25]


# ---------------------------------------------------------------- appeals
class AppealButton(discord.ui.DynamicItem[discord.ui.Button], template=r"hr:appeal:(?P<case>\d+)"):
    """sits on the infraction DM. The case number is in its id, so it works after a restart."""

    def __init__(self, case: int):
        super().__init__(discord.ui.Button(label="Appeal", style=discord.ButtonStyle.secondary,
                                           custom_id=f"hr:appeal:{case}"))
        self.case = case

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["case"]))

    async def callback(self, interaction: discord.Interaction):
        inf = load()["infractions"].get(str(self.case))
        if not inf or inf["user_id"] != interaction.user.id:
            await interaction.response.send_message("I can't find that infraction.", ephemeral=True)
            return
        if not inf["active"]:
            await interaction.response.send_message("That infraction has already been revoked.", ephemeral=True)
            return
        if inf.get("appeal"):
            await interaction.response.send_message("You've already appealed this one.", ephemeral=True)
            return
        await interaction.response.send_modal(AppealForm(self.case))


class AppealForm(discord.ui.Modal, title="Appeal an infraction"):
    reason = discord.ui.TextInput(label="Why should it be removed?", style=discord.TextStyle.paragraph,
                                  max_length=1000)

    def __init__(self, case: int):
        super().__init__()
        self.case = case

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.client.get_channel(LOG_CHANNEL_ID)
        if channel is None:
            await interaction.response.send_message("Appeals aren't set up yet. Message Management directly.", ephemeral=True)
            return
        async with lock:
            data = load()
            inf = data["infractions"].get(str(self.case))
            if not inf or inf.get("appeal"):
                await interaction.response.send_message("This one has already been appealed.", ephemeral=True)
                return
            inf["appeal"] = {"text": self.reason.value.strip(), "status": "pending", "at": time.time()}
            jsonfile.save(DATA_FILE, data)
        e = embed(f"Appeal for case #{self.case}")
        e.add_field(name="From", value=f"<@{inf['user_id']}>")
        e.add_field(name="Infraction", value=f"{inf['type']}: {inf['reason']}"[:1024], inline=False)
        e.add_field(name="Their appeal", value=inf["appeal"]["text"][:1024], inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(AppealDecision(self.case, "yes"))
        view.add_item(AppealDecision(self.case, "no"))
        await channel.send(embed=e, view=view)
        await interaction.response.send_message("Your appeal has been sent to Management. I'll DM you when it's decided.",
                                                ephemeral=True)


class AppealDecision(discord.ui.DynamicItem[discord.ui.Button], template=r"hr:decide:(?P<answer>yes|no):(?P<case>\d+)"):
    def __init__(self, case: int, answer: str):
        label, style = ("Accept appeal", discord.ButtonStyle.success) if answer == "yes" else ("Deny appeal", discord.ButtonStyle.danger)
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"hr:decide:{answer}:{case}"))
        self.case, self.answer = case, answer

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["case"]), match["answer"])

    async def callback(self, interaction: discord.Interaction):
        if not perms.is_management(interaction.user):
            await interaction.response.send_message("Only Management can decide appeals.", ephemeral=True)
            return
        accepted = self.answer == "yes"
        async with lock:
            data = load()
            inf = data["infractions"].get(str(self.case))
            if not inf or not inf.get("appeal") or inf["appeal"]["status"] != "pending":
                await interaction.response.send_message("Someone has already dealt with this appeal.", ephemeral=True)
                return
            inf["appeal"].update(status="accepted" if accepted else "denied", by=interaction.user.id)
            if accepted:
                inf.update(active=False, revoked_by=interaction.user.id, revoke_reason="Appeal accepted",
                           revoked_at=time.time())
            jsonfile.save(DATA_FILE, data)

        e = interaction.message.embeds[0]
        e.add_field(name="Decision", value=f"{'Accepted' if accepted else 'Denied'} by {interaction.user.mention}",
                    inline=False)
        await interaction.response.edit_message(embed=e, view=None)
        if accepted:
            portal.send_revoke(portal.infraction_id(self.case, inf), "Appeal accepted", interaction.user)
        text = (f"Your appeal for case #{self.case} ({inf['type']}) was accepted, and it's been removed."
                if accepted else f"Your appeal for case #{self.case} ({inf['type']}) was looked at and denied.")
        await dm(interaction.client, inf["user_id"], embed("Appeal decided", text))


# ---------------------------------------------------------------- sending things
async def dm(client, user_id: int, e: discord.Embed, view: discord.ui.View | None = None) -> bool:
    try:
        user = client.get_user(user_id) or await client.fetch_user(user_id)
        await user.send(embed=e, view=view) if view else await user.send(embed=e)
        return True
    except discord.HTTPException:
        return False


async def post(client, channel_id: int, e: discord.Embed, content: str | None = None):
    if not channel_id:
        return
    channel = client.get_channel(channel_id)
    if channel is None:
        return
    try:
        await channel.send(content=content, embed=e, allowed_mentions=discord.AllowedMentions(users=True))
    except discord.HTTPException as err:
        print(f"[hr] couldn't post in {channel_id}: {err}")


async def roblox_account(guild_id: int, member) -> dict | None:
    """someone's Roblox account: one Management linked by hand wins, otherwise ask Bloxlink"""
    linked = load()["roblox"].get(str(member.id))
    if linked:
        return {**linked, "source": "manual"}
    try:
        found = await roblox.from_bloxlink(guild_id, member.id)
    except roblox.ERRORS as e:
        print(f"[hr] Bloxlink lookup failed for {member}: {e}")
        return None
    if found:
        return {"id": found[0], "name": found[1], "source": "bloxlink"}
    return None


async def tell_portal(guild_id: int, member, external_id: str, kind: str, reason: str, by, at: float):
    """put it on their record on the website, if the portal is set up and we know their Roblox account"""
    if not portal.ENABLED:
        return
    account = await roblox_account(guild_id, member)
    if account:
        portal.send_action(external_id, kind, account["id"], reason, by, at)
    else:
        print(f"[hr] no Roblox account found for {member}, so this {kind} isn't on the website")


def leave_status(user_id: int) -> str:
    """read the leave module's data, if it's in use"""
    from datetime import date
    data = jsonfile.load("loa_data.json", {"items": {}})
    today = date.today().isoformat()
    for r in data["items"].values():
        if r["user_id"] == user_id and r["status"] == "approved" and r["end"] >= today:
            if r["start"] <= today:
                return f"Away until {r['end']}"
            return f"Booked off {r['start']} to {r['end']}"
    return "Not on leave"


# ---------------------------------------------------------------- the cog
class HR(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(AppealButton, AppealDecision)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(AppealButton, AppealDecision)
        await roblox.close()

    staff = app_commands.Group(name="staff", description="Promotions, demotions and staff profiles", guild_only=True)
    infraction = app_commands.Group(name="infraction", description="Staff infractions", guild_only=True)

    # ------------------------------------------------ promotions
    async def change_rank(self, interaction, member, give, take, roblox_rank, reason, promotion: bool):
        problem = target_problem(interaction, member)
        for role in (give, take):
            problem = problem or (role_problem(interaction, role) if role else None)
        if promotion and give in member.roles:
            problem = problem or f"{member.mention} already has {give.mention}."
        if not promotion and take not in member.roles:
            problem = problem or f"{member.mention} doesn't have {take.mention}."
        if roblox_rank and not group.enabled:
            problem = problem or "Roblox ranking isn't set up. Add ROBLOX_GROUP_ID to .env."
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        link = None
        if roblox_rank:
            link = await roblox_account(interaction.guild_id, member)
            if not link:
                await interaction.followup.send(
                    f"I can't find {member.mention}'s Roblox account. They need to verify with Bloxlink, "
                    "or you can link it with `/staff roblox`.", ephemeral=True)
                return
        word = "Promoted" if promotion else "Demoted"
        try:
            if give:
                await member.add_roles(give, reason=f"{word} by {interaction.user}: {reason}")
            if take and take in member.roles:
                await member.remove_roles(take, reason=f"{word} by {interaction.user}: {reason}")
        except discord.Forbidden:
            await interaction.followup.send("I'm not allowed to change their roles. Check my role is above theirs.",
                                            ephemeral=True)
            return

        roblox_note = ""
        roblox_name = None
        if roblox_rank:
            try:
                roblox_name = await group.set_rank(link["id"], roblox_rank)
                roblox_note = f" Their Roblox rank is now **{roblox_name}**."
            except roblox.ERRORS as e:
                roblox_note = f" Their Discord roles changed, but the Roblox rank didn't: {e}"

        at = time.time()
        async with lock:
            data = load()
            data["promotions"].append({
                "type": "promotion" if promotion else "demotion",
                "user_id": member.id, "by": interaction.user.id,
                "gave": give.id if give else None, "took": take.id if take else None,
                "roblox_rank": roblox_name, "reason": reason, "at": at,
            })
            jsonfile.save(DATA_FILE, data)

        changes = []
        if give:
            changes.append(f"Given {give.mention}")
        if take:
            changes.append(f"Removed {take.mention}")
        if roblox_name:
            changes.append(f"Roblox rank: {roblox_name}")

        log = embed(f"{word}: {member.display_name}")
        log.add_field(name="Staff member", value=member.mention)
        log.add_field(name="By", value=interaction.user.mention)
        log.add_field(name="Changes", value="\n".join(changes), inline=False)
        log.add_field(name="Reason", value=reason, inline=False)
        await post(self.bot, LOG_CHANNEL_ID, log)

        if promotion:
            new = give.name
            await dm(self.bot, member.id, embed(
                "You've been promoted",
                f"Congratulations, you've been promoted to **{new}** at The Farmers Oak.\n\n**Reason:** {reason}"))
            if PROMOTIONS_CHANNEL_ID:
                await post(self.bot, PROMOTIONS_CHANNEL_ID, embed(
                    "Promotion", f"Congratulations to {member.mention}, who has been promoted to {give.mention}!\n\n{reason}"))
        else:
            await dm(self.bot, member.id, embed(
                "You've been demoted",
                "You've been demoted at The Farmers Oak"
                + (f" to **{give.name}**" if give else "") + f".\n\n**Reason:** {reason}\n\n"
                "If you've got questions, have a word with Management."))

        await interaction.followup.send(f"{word} {member.mention}.{roblox_note}", ephemeral=True)
        kind = "promotion" if promotion else "demotion"
        await tell_portal(interaction.guild_id, member, f"{kind}:{member.id}:{int(at * 1000)}", kind, reason,
                          interaction.user, at)

    @staff.command(name="promote", description="Promote a staff member")
    @app_commands.describe(member="who's being promoted", role="the role they're getting",
                           remove="a role to take off them, like their old rank",
                           roblox_rank="their new rank in the Roblox group", reason="why")
    @app_commands.autocomplete(roblox_rank=rank_choices)
    @perms.management_only()
    async def promote(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role,
                      reason: str, remove: discord.Role | None = None, roblox_rank: str | None = None):
        await self.change_rank(interaction, member, role, remove, roblox_rank, reason.strip()[:500], True)

    @staff.command(name="demote", description="Demote a staff member")
    @app_commands.describe(member="who's being demoted", role="the role being taken off them",
                           give="a lower role to give them instead",
                           roblox_rank="their new rank in the Roblox group", reason="why")
    @app_commands.autocomplete(roblox_rank=rank_choices)
    @perms.management_only()
    async def demote(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role,
                     reason: str, give: discord.Role | None = None, roblox_rank: str | None = None):
        await self.change_rank(interaction, member, give, role, roblox_rank, reason.strip()[:500], False)

    @staff.command(name="roblox", description="Link a staff member's Roblox account, for group ranking")
    @app_commands.describe(member="the staff member", username="their Roblox username")
    @perms.management_only()
    async def link_roblox(self, interaction: discord.Interaction, member: discord.Member, username: str):
        await interaction.response.defer(ephemeral=True)
        try:
            found = await roblox.find_user(username)
        except roblox.ERRORS as e:
            await interaction.followup.send(f"Couldn't reach Roblox: {e}", ephemeral=True)
            return
        if not found:
            await interaction.followup.send(f"There's no Roblox account called `{username}`.", ephemeral=True)
            return
        user_id, name = found
        async with lock:
            data = load()
            data["roblox"][str(member.id)] = {"id": user_id, "name": name}
            jsonfile.save(DATA_FILE, data)
        await interaction.followup.send(
            f"Linked {member.mention} to Roblox account **{name}** (https://www.roblox.com/users/{user_id}/profile).",
            ephemeral=True)

    @staff.command(name="profile", description="See a staff member's HR profile")
    @app_commands.describe(member="leave blank for your own")
    @perms.staff_only()
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.defer(ephemeral=True)  # the Bloxlink lookup can take a moment
        data = load()
        can_see_infractions = perms.is_management(interaction.user) or member.id == interaction.user.id

        e = discord.Embed(title=f"Staff profile: {member.display_name}", colour=COLOUR)
        e.set_thumbnail(url=member.display_avatar.url)
        rank = member.top_role.mention if not member.top_role.is_default() else "None"
        e.add_field(name="Rank", value=rank)
        e.add_field(name="In the server since", value=discord.utils.format_dt(member.joined_at, "D") if member.joined_at else "Unknown")
        link = await roblox_account(interaction.guild_id, member)
        if link:
            where = " (Bloxlink)" if link.get("source") == "bloxlink" else ""
            e.add_field(name="Roblox", value=f"[{link['name']}](https://www.roblox.com/users/{link['id']}/profile){where}")
        else:
            e.add_field(name="Roblox", value="Not linked")
        e.add_field(name="Leave", value=leave_status(member.id))

        history = [p for p in data["promotions"] if p["user_id"] == member.id][-5:]
        lines = []
        for p in reversed(history):
            what = f"<@&{p['gave']}>" if p["gave"] else (f"lost <@&{p['took']}>" if p["took"] else "")
            lines.append(f"{'Promoted' if p['type'] == 'promotion' else 'Demoted'} {what} {short_date(p['at'])}")
        e.add_field(name="Promotions and demotions", value="\n".join(lines) or "None yet", inline=False)

        if can_see_infractions:
            mine = sorted((int(k), v) for k, v in data["infractions"].items() if v["user_id"] == member.id)
            active = sum(1 for _, v in mine if v["active"])
            lines = [f"#{case} {v['type']} {short_date(v['at'])}" + ("" if v["active"] else " (revoked)")
                     + f": {v['reason'][:60]}" for case, v in reversed(mine[-5:])]
            e.add_field(name=f"Infractions ({active} active)", value="\n".join(lines) or "None", inline=False)

        roles = [r.mention for r in reversed(member.roles) if not r.is_default()][:15]
        e.add_field(name="Roles", value=" ".join(roles) or "None", inline=False)
        e.set_footer(text=FOOTER)
        await interaction.followup.send(embed=e, ephemeral=True)

    # ------------------------------------------------ infractions
    @infraction.command(name="give", description="Give a staff member an infraction")
    @app_commands.describe(member="the staff member", type="how serious it is", reason="what happened")
    @app_commands.choices(type=[app_commands.Choice(name=t, value=t) for t in INFRACTION_TYPES])
    @perms.management_only()
    async def give(self, interaction: discord.Interaction, member: discord.Member,
                   type: app_commands.Choice[str], reason: str):
        problem = target_problem(interaction, member)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        reason = reason.strip()[:500]
        roblox_note = ""
        if type.value == "Termination":
            if not group.enabled:
                roblox_note = " Roblox group removal wasn't done because ranking isn't configured."
            else:
                account = await roblox_account(interaction.guild_id, member)
                if not account:
                    roblox_note = " Roblox group removal wasn't done because I couldn't find their linked account."
                else:
                    try:
                        await group.remove_member(account["id"])
                        roblox_note = f" Removed **{account['name']}** from the Roblox group."
                    except roblox.ERRORS as e:
                        roblox_note = f" Roblox group removal failed: {e}"
        async with lock:
            data = load()
            case = data["next_case"]
            data["next_case"] += 1
            data["infractions"][str(case)] = {
                "user_id": member.id, "type": type.value, "reason": reason,
                "by": interaction.user.id, "at": time.time(), "active": True,
            }
            jsonfile.save(DATA_FILE, data)

        notice = embed(f"You've received a {type.value.lower()}",
                       f"**Reason:** {reason}\n\nCase #{case}. If you think this is wrong, press **Appeal** below.")
        view = discord.ui.View(timeout=None)
        view.add_item(AppealButton(case))
        told = await dm(self.bot, member.id, notice, view)

        log = embed(f"Infraction #{case}: {type.value}")
        log.add_field(name="Staff member", value=member.mention)
        log.add_field(name="Given by", value=interaction.user.mention)
        log.add_field(name="Reason", value=reason, inline=False)
        log.add_field(name="DM", value="Sent" if told else "Their DMs are closed", inline=False)
        await post(self.bot, LOG_CHANNEL_ID, log)
        await interaction.followup.send(
            f"Case #{case}: {type.value.lower()} given to {member.mention}."
            + roblox_note
            + ("" if told else " Their DMs are closed, so they haven't been told."), ephemeral=True)
        inf = data["infractions"][str(case)]
        await tell_portal(interaction.guild_id, member, portal.infraction_id(case, inf), type.value.lower(), reason,
                          interaction.user, inf["at"])

    @infraction.command(name="revoke", description="Take an infraction back")
    @app_commands.describe(case="the case number", reason="why it's being removed")
    @perms.management_only()
    async def revoke(self, interaction: discord.Interaction, case: int, reason: str):
        async with lock:
            data = load()
            inf = data["infractions"].get(str(case))
            if not inf:
                await interaction.response.send_message(f"There's no case #{case}.", ephemeral=True)
                return
            if not inf["active"]:
                await interaction.response.send_message(f"Case #{case} is already revoked.", ephemeral=True)
                return
            inf.update(active=False, revoked_by=interaction.user.id, revoke_reason=reason.strip()[:300],
                       revoked_at=time.time())
            jsonfile.save(DATA_FILE, data)
        await interaction.response.defer(ephemeral=True)
        await dm(self.bot, inf["user_id"], embed(
            "Infraction removed", f"Your {inf['type'].lower()} (case #{case}) has been removed.\n\n**Reason:** {inf['revoke_reason']}"))
        log = embed(f"Infraction #{case} revoked")
        log.add_field(name="Staff member", value=f"<@{inf['user_id']}>")
        log.add_field(name="Revoked by", value=interaction.user.mention)
        log.add_field(name="Reason", value=inf["revoke_reason"], inline=False)
        await post(self.bot, LOG_CHANNEL_ID, log)
        await interaction.followup.send(f"Case #{case} revoked.", ephemeral=True)
        portal.send_revoke(portal.infraction_id(case, inf), inf["revoke_reason"], interaction.user)

    @infraction.command(name="view", description="Look up an infraction by its case number")
    @app_commands.describe(case="the case number")
    @perms.staff_only()
    async def view(self, interaction: discord.Interaction, case: int):
        inf = load()["infractions"].get(str(case))
        if not inf or not (perms.is_management(interaction.user) or inf["user_id"] == interaction.user.id):
            await interaction.response.send_message(f"There's no case #{case} you can see.", ephemeral=True)
            return
        e = embed(f"Case #{case}: {inf['type']}")
        e.add_field(name="Staff member", value=f"<@{inf['user_id']}>")
        e.add_field(name="Given by", value=f"<@{inf['by']}>")
        e.add_field(name="When", value=f"<t:{int(inf['at'])}:F>", inline=False)
        e.add_field(name="Reason", value=inf["reason"], inline=False)
        status = "Active" if inf["active"] else f"Revoked by <@{inf['revoked_by']}>: {inf.get('revoke_reason', '')}"
        e.add_field(name="Status", value=status, inline=False)
        if inf.get("appeal"):
            e.add_field(name="Appeal", value=f"{inf['appeal']['status'].title()}: {inf['appeal']['text'][:500]}", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(HR(bot))
