"""
HR: promotions, infractions and staff profiles.

/staff promote <member> <role>     Management: give a role (optionally take one away and set their
                                   Roblox group rank), DM them, announce it and log it
/staff robloxsetrank <member> <rank>  Management: set someone's Roblox group rank on its own, and log it
/staff profile [member]            staff: rank, roles, Roblox account, leave, promotions and infractions
/staff roblox <member> <username>  Management: link someone's Roblox account by hand. Not needed for
                                   anyone verified with Bloxlink, if BLOXLINK_API_KEY is set.

/infraction give <member> <type>   Management: warning, strike, demotion or termination, with a case
                                   number. The staff member gets a DM with an Appeal button.
/infraction revoke <case>          Management: take an infraction back
/infraction view <case>            Management, or the person it was given to

Appeals go to HR_LOG_CHANNEL_ID with Accept and Deny buttons for Management. Accepting one
revokes the infraction. Everything is logged in HR_LOG_CHANNEL_ID and saved in hr_data.json.
Infractions and promotions also go on the website's staff portal (see portalsync.py).

Roblox group ranking: set ROBLOX_GROUP_ID, and give ROBLOX_API_KEY the group:read and group:write
permissions. The key's owner has to outrank any role the bot gives out.
"""
import asyncio
import time

import discord
from discord import app_commands
from discord.ext import commands

import jsonfile
import perms
import portal
import roblox
import settings
import style

LOG_CHANNEL_ID = settings.number("HR_LOG_CHANNEL_ID")
PROMOTIONS_CHANNEL_ID = settings.number("PROMOTIONS_CHANNEL_ID")
GROUP_ID = settings.text("ROBLOX_GROUP_ID")
DATA_FILE = "hr_data.json"
SECTION = "HR"

INFRACTION_TYPES = ["Warning", "Strike", "Demotion", "Termination"]
INFRACTION_COLOURS = {"Warning": style.AMBER, "Strike": style.AMBER, "Demotion": style.RED, "Termination": style.RED}

lock = asyncio.Lock()


def load():
    return jsonfile.load(DATA_FILE, {"next_case": 1, "infractions": {}, "promotions": [], "roblox": {}})


def embed(title: str, description: str | None = None, colour: discord.Colour = style.GREEN,
          log: bool = False) -> discord.Embed:
    return style.embed(title, description, colour=colour, section=SECTION, log=log)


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
        e = embed(f"Appeal | Case #{self.case}", colour=style.AMBER, log=True)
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
        e.colour = style.SUCCESS if accepted else style.RED
        e.add_field(name="Decision", value=f"{'Accepted' if accepted else 'Denied'} by {interaction.user.mention}",
                    inline=False)
        await interaction.response.edit_message(embed=e, view=None)
        if accepted:
            portal.send_revoke(portal.infraction_id(self.case, inf), "Appeal accepted", interaction.user)
        text = (f"Your appeal for case #{self.case} ({inf['type']}) was accepted, and it's been removed."
                if accepted else f"Your appeal for case #{self.case} ({inf['type']}) was looked at and denied.")
        await dm(interaction.client, inf["user_id"], embed("Appeal decided", text, style.SUCCESS if accepted else style.RED, log=True))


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

    staff = app_commands.Group(name="staff", description="Promotions, Roblox ranks and staff profiles", guild_only=True)
    infraction = app_commands.Group(name="infraction", description="Staff infractions", guild_only=True)

    # ------------------------------------------------ promotions and Roblox ranks
    async def find_rank(self, interaction, value: str | None) -> dict | None:
        """the group role picked (or typed) for a rank option. Says what's wrong and returns None if it's no good.
        Call it after deferring: looking the ranks up can take Roblox a moment."""
        if not group.enabled:
            await interaction.followup.send("Roblox ranking isn't set up. Add ROBLOX_GROUP_ID to .env.", ephemeral=True)
            return None
        try:
            roles = await group.roles()
        except roblox.ERRORS as e:
            print(f"[hr] couldn't load the Roblox group's ranks: {e}")
            await interaction.followup.send("Roblox isn't answering right now, try again in a minute.", ephemeral=True)
            return None
        typed = value.strip().lower()
        for r in roles:
            if r.get("rank", 0) in (0, 255):
                continue  # guests and the owner can't be given out
            if typed in (str(r.get("id")), str(r.get("displayName", "")).lower()):
                return r
        await interaction.followup.send("That isn't a rank in the Roblox group. Pick one from the list.", ephemeral=True)
        return None

    async def roblox_link(self, interaction, member) -> dict | None:
        link = await roblox_account(interaction.guild_id, member)
        if not link:
            await interaction.followup.send(
                f"I can't find {member.mention}'s Roblox account. They need to verify with Bloxlink, "
                "or you can link it with `/staff roblox`.", ephemeral=True)
        return link

    @staff.command(name="promote", description="Promote a staff member")
    @app_commands.describe(member="who's being promoted", role="the role they're getting",
                           remove="a role to take off them, like their old rank",
                           roblox_rank="their new rank in the Roblox group", reason="why")
    @app_commands.autocomplete(roblox_rank=rank_choices)
    @perms.management_only()
    async def promote(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role,
                      reason: str, remove: discord.Role | None = None, roblox_rank: str | None = None):
        reason = reason.strip()[:500]
        problem = target_problem(interaction, member)
        for r in (role, remove):
            problem = problem or (role_problem(interaction, r) if r else None)
        if role in member.roles:
            problem = problem or f"{member.mention} already has {role.mention}."
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        rank = None
        if roblox_rank:
            rank = await self.find_rank(interaction, roblox_rank)
            if not rank:
                return
        link = None
        if rank:
            link = await self.roblox_link(interaction, member)
            if not link:
                return
        try:
            await member.add_roles(role, reason=f"Promoted by {interaction.user}: {reason}")
            if remove and remove in member.roles:
                await member.remove_roles(remove, reason=f"Promoted by {interaction.user}: {reason}")
        except discord.Forbidden:
            await interaction.followup.send("I'm not allowed to change their roles. Check my role is above theirs.",
                                            ephemeral=True)
            return

        roblox_note = ""
        roblox_name = None
        if rank:
            try:
                roblox_name = await group.set_rank(link["id"], str(rank["id"]))
                roblox_note = f" Their Roblox rank is now **{roblox_name}**."
            except roblox.ERRORS as e:
                print(f"[hr] Roblox rank change failed for {member}: {e}")
                roblox_note = " Their Discord roles changed, but the Roblox rank didn't. Try `/staff robloxsetrank`."

        at = time.time()
        async with lock:
            data = load()
            data["promotions"].append({
                "type": "promotion", "user_id": member.id, "by": interaction.user.id,
                "gave": role.id, "took": remove.id if remove else None,
                "roblox_rank": roblox_name, "reason": reason, "at": at,
            })
            jsonfile.save(DATA_FILE, data)

        changes = [f"Given {role.mention}"]
        if remove:
            changes.append(f"Removed {remove.mention}")
        if roblox_name:
            changes.append(f"Roblox rank: {roblox_name}")

        log = embed(f"Promoted | {member.display_name}", colour=style.SUCCESS, log=True)
        log.add_field(name="Staff member", value=member.mention)
        log.add_field(name="By", value=interaction.user.mention)
        log.add_field(name="Changes", value="\n".join(changes), inline=False)
        log.add_field(name="Reason", value=reason, inline=False)
        await post(self.bot, LOG_CHANNEL_ID, log)

        await dm(self.bot, member.id, embed(
            "You've been promoted",
            f"Congratulations, you've been promoted to **{role.name}** at The Farmers Oak.\n\n**Reason:** {reason}",
            style.SUCCESS, log=True))
        if PROMOTIONS_CHANNEL_ID:
            await post(self.bot, PROMOTIONS_CHANNEL_ID, embed(
                "Promotion", f"Congratulations to {member.mention}, who has been promoted to {role.mention}!\n\n{reason}",
                style.SUCCESS))

        await interaction.followup.send(f"Promoted {member.mention}.{roblox_note}", ephemeral=True)
        await tell_portal(interaction.guild_id, member, f"promotion:{member.id}:{int(at * 1000)}", "promotion", reason,
                          interaction.user, at)

    @staff.command(name="robloxsetrank", description="Set a staff member's rank in the Roblox group")
    @app_commands.describe(member="the staff member", rank="their new rank in the Roblox group", reason="why")
    @app_commands.autocomplete(rank=rank_choices)
    @perms.management_only()
    async def roblox_set_rank(self, interaction: discord.Interaction, member: discord.Member, rank: str, reason: str):
        reason = reason.strip()[:500]
        problem = target_problem(interaction, member)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        picked = await self.find_rank(interaction, rank)
        if not picked:
            return
        link = await self.roblox_link(interaction, member)
        if not link:
            return
        try:
            name = await group.set_rank(link["id"], str(picked["id"]))
        except roblox.RobloxError as e:
            # our own errors (like "They aren't in the Roblox group.") are written to be read
            await interaction.followup.send(f"The Roblox rank didn't change. {e}", ephemeral=True)
            return
        except roblox.ERRORS as e:
            print(f"[hr] Roblox rank change failed for {member}: {e}")
            await interaction.followup.send("Roblox isn't answering right now, so the rank didn't change. "
                                            "Try again in a minute.", ephemeral=True)
            return

        profile = f"[{link['name']}](https://www.roblox.com/users/{link['id']}/profile)"
        log = embed(f"Roblox rank set | {member.display_name}", log=True)
        log.add_field(name="Staff member", value=f"{member.mention} ({profile})")
        log.add_field(name="By", value=interaction.user.mention)
        log.add_field(name="New rank", value=name)
        log.add_field(name="Reason", value=reason, inline=False)
        await post(self.bot, LOG_CHANNEL_ID, log)
        await interaction.followup.send(f"{member.mention}'s Roblox rank is now **{name}**.", ephemeral=True)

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

        e = embed(f"Staff profile | {member.display_name}")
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
                       f"**Reason:** {reason}\n\nCase #{case}. If you think this is wrong, press **Appeal** below.",
                       INFRACTION_COLOURS[type.value], log=True)
        view = discord.ui.View(timeout=None)
        view.add_item(AppealButton(case))
        told = await dm(self.bot, member.id, notice, view)

        log = embed(f"Infraction #{case} | {type.value}", colour=INFRACTION_COLOURS[type.value], log=True)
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
            "Infraction removed", f"Your {inf['type'].lower()} (case #{case}) has been removed.\n\n**Reason:** {inf['revoke_reason']}",
            style.SUCCESS, log=True))
        log = embed(f"Infraction #{case} | Revoked", colour=style.SUCCESS, log=True)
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
        e = embed(f"Case #{case} | {inf['type']}", colour=INFRACTION_COLOURS.get(inf["type"], style.GREEN) if inf["active"] else style.GREY)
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
