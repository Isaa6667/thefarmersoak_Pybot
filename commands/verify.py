"""
Linking Discord members to their Roblox account, through Bloxlink or without it ("method" in the settings).

/verify                  anyone: link your Roblox account, or update your roles and nickname
/whois                   staff: who a member is on Roblox, or who a Roblox user is on Discord
/verification panel      Management: post the message with the Verify button
/verification import     Management: copy everyone's link over from Bloxlink (do this before removing it)
/verification unlink     Management: remove someone's link

With Bloxlink, /verify looks up who they verified as there. Without it, to prove an account is theirs people put a few words we give them in their Roblox About. Those words
only work for that person and that account, and run out after 15 minutes.

Settings are in config.json under "verify", or on the dashboard. Roles for group ranks are in rolesync.py.
"""
import asyncio
import secrets
import time

import discord
from discord import app_commands
from discord.ext import commands

import links
import perms
import roblox
import settings
import style

SECTION = "Verification"
CODE_LASTS = 15 * 60

# plain words, so Roblox's text filter leaves them alone
WORDS = ("apple barn bread bridge butter candle carrot castle cheese cherry cider clover cottage daisy "
         "farmer feather field forest garden hedge honey kettle ladder lantern maple meadow mill oak "
         "orchard pasture pepper pickle plum pond potato pumpkin river saddle stable tractor turnip "
         "valley village wagon walnut wheat willow window").split()

# (Discord ID) -> (Roblox ID, username, words, when they run out). Lost on a restart, people just start again.
pending: dict[int, tuple[int, str, str, float]] = {}


async def log(client, e: discord.Embed):
    channel_id = settings.get("verify")["log_channel_id"]
    channel = client.get_channel(int(channel_id)) if channel_id else None
    if channel:
        try:
            await channel.send(embed=e)
        except discord.HTTPException as err:
            print(f"[verify] couldn't post in the log channel: {err}")


async def update_member(client, member: discord.Member, roblox_id: int, name: str) -> list[str]:
    """give a verified member their roles and nickname. Returns anything that didn't work, in plain words."""
    config, problems = settings.get("verify"), []
    guild = member.guild

    async def attempt(action, problem: str):
        try:
            await action
        except discord.HTTPException:
            problems.append(problem)

    give = guild.get_role(int(config["verified_role_id"] or 0))
    take = guild.get_role(int(config["unverified_role_id"] or 0))
    if give and give not in member.roles:
        await attempt(member.add_roles(give, reason="Verified their Roblox account"), f"I couldn't give you {give.name}.")
    if take and take in member.roles:
        await attempt(member.remove_roles(take, reason="Verified their Roblox account"), f"I couldn't remove {take.name}.")

    if config["nickname"] and member.id != guild.owner_id:  # nobody can rename the owner
        display = name
        if "{display}" in config["nickname"]:
            try:
                display = (await roblox.profile(roblox_id)).get("displayName") or name
            except roblox.ERRORS:
                pass
        nick = config["nickname"].replace("{roblox}", name).replace("{display}", display)[:32]
        if nick != member.display_name:
            await attempt(member.edit(nick=nick, reason="Verified their Roblox account"), "I couldn't change your nickname.")

    sync = client.get_cog("RoleSync")
    if sync:
        from commands import rolesync
        if rolesync.MANAGED:
            try:
                await sync.apply(member, fresh=True)
            except (discord.HTTPException, *roblox.ERRORS) as e:
                print(f"[verify] role sync for {member}: {e}")
                problems.append("I couldn't update your group rank roles.")
    return problems


def forget_cached(client, discord_id: int):
    """role sync remembers accounts for a few hours"""
    sync = client.get_cog("RoleSync")
    if sync:
        sync.accounts.pop(discord_id, None)


async def undo_member(guild: discord.Guild, discord_id: int):
    """take the verified role off someone whose link has gone"""
    config = settings.get("verify")
    member = guild.get_member(discord_id)
    role = guild.get_role(int(config["verified_role_id"] or 0))
    waiting = guild.get_role(int(config["unverified_role_id"] or 0))
    if member is None:
        return
    try:
        if role and role in member.roles:
            await member.remove_roles(role, reason="Roblox account unlinked")
        if waiting and waiting not in member.roles:
            await member.add_roles(waiting, reason="Roblox account unlinked")
    except discord.HTTPException as e:
        print(f"[verify] couldn't update {member}'s roles after unlinking: {e}")


class UsernameForm(discord.ui.Modal, title="Verify your Roblox account"):
    username = discord.ui.TextInput(label="Your Roblox username", min_length=3, max_length=20,
                                    placeholder="Not your display name")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            found = await roblox.find_user(self.username.value)
        except roblox.ERRORS:
            return await interaction.followup.send("Roblox isn't answering right now. Try again in a minute.", ephemeral=True)
        if not found:
            return await interaction.followup.send("There's no Roblox account with that username. Check the spelling and try again.",
                                                   ephemeral=True)
        roblox_id, name = found
        words = " ".join(secrets.choice(WORDS) for _ in range(6))
        now = time.time()
        for old in [k for k, v in pending.items() if v[3] < now]:
            del pending[old]
        pending[interaction.user.id] = (roblox_id, name, words, now + CODE_LASTS)
        e = style.embed(f"Verify | {name}", (
            f"1. Open [your Roblox profile](https://www.roblox.com/users/{roblox_id}/profile) and edit your **About**.\n"
            f"2. Add these words anywhere in it and save:\n```{words}```\n"
            "3. Come back and press **I've added them**.\n\n"
            "You can take them out again once you're verified. They run out in 15 minutes."))
        await interaction.followup.send(embed=e, view=CheckView(), ephemeral=True)


class CheckView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=CODE_LASTS)

    @discord.ui.button(label="I've added them", style=discord.ButtonStyle.success)
    async def check(self, interaction: discord.Interaction, _):
        await interaction.response.defer(ephemeral=True, thinking=True)
        wait = pending.get(interaction.user.id)
        if not wait or wait[3] < time.time():
            return await interaction.followup.send("Those words have run out. Start again with `/verify`.", ephemeral=True)
        roblox_id, name, words, _ = wait
        try:
            about = (await roblox.profile(roblox_id)).get("description") or ""
        except roblox.ERRORS:
            return await interaction.followup.send("Roblox isn't answering right now. Try again in a minute.", ephemeral=True)
        if words not in " ".join(about.lower().split()):
            return await interaction.followup.send(
                f"I can't see the words in **{name}**'s About yet. Check you saved it, wait a few seconds and press the button again.",
                ephemeral=True)
        if pending.pop(interaction.user.id, None) is None:
            return  # the button was pressed twice
        before = links.save(interaction.user.id, roblox_id, name, "verified")
        if before:
            forget_cached(interaction.client, before)
            await undo_member(interaction.guild, before)
        problems = await update_member(interaction.client, interaction.user, roblox_id, name)
        await interaction.followup.send("\n".join([f"You're verified as **{name}**.", *problems]), ephemeral=True)
        e = style.embed(f"Verified | {name}", colour=style.SUCCESS, section=SECTION, log=True)
        e.add_field(name="Member", value=f"{interaction.user.mention} (`{interaction.user.id}`)")
        e.add_field(name="Roblox", value=f"[{name}](https://www.roblox.com/users/{roblox_id}/profile)")
        if before:
            e.add_field(name="Moved from", value=f"<@{before}> (`{before}`), who was linked to it before", inline=False)
        await log(interaction.client, e)


class AlreadyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Use a different account", style=discord.ButtonStyle.secondary)
    async def change(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(UsernameForm())


async def through_bloxlink(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    member = interaction.user
    try:
        found = await roblox.from_bloxlink(interaction.guild_id, member.id)
    except roblox.ERRORS as e:
        print(f"[verify] Bloxlink lookup for {member}: {e}")
        return await interaction.followup.send("Bloxlink isn't answering right now. Try again in a minute.", ephemeral=True)
    if not found:
        return await interaction.followup.send(
            "You haven't verified with Bloxlink yet. Sign in at <https://blox.link> and add your Roblox account, "
            "then come back and press **Verify** again.", ephemeral=True)
    before = links.find(member.id)
    # Bloxlink lets two Discord accounts share a Roblox one, so leave the other person's link alone
    if before != found and links.owner(found[0]) in (None, member.id):
        links.save(member.id, *found, "bloxlink")
    problems = await update_member(interaction.client, member, *found)
    await interaction.followup.send("\n".join([
        f"You're verified as **{found[1]}**, and your roles are up to date.", *problems,
        "Wrong account? Change it on Bloxlink, then press **Verify** again."]), ephemeral=True)
    if before != found:
        e = style.embed(f"Verified | {found[1]}", colour=style.SUCCESS, section=SECTION, log=True)
        e.add_field(name="Member", value=f"{member.mention} (`{member.id}`)")
        e.add_field(name="Roblox", value=f"[{found[1]}](https://www.roblox.com/users/{found[0]}/profile)")
        await log(interaction.client, e)


async def begin(interaction: discord.Interaction):
    """what /verify and the panel button both do"""
    if roblox.using_bloxlink():
        return await through_bloxlink(interaction)
    link = links.find(interaction.user.id)
    if not link:
        return await interaction.response.send_modal(UsernameForm())
    await interaction.response.defer(ephemeral=True, thinking=True)
    problems = await update_member(interaction.client, interaction.user, *link)
    await interaction.followup.send(
        "\n".join([f"You're verified as **{link[1]}**, and I've updated your roles.", *problems]),
        view=AlreadyView(), ephemeral=True)


class PanelView(discord.ui.View):
    """a fixed button id, so the panel keeps working after a restart"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify", style=discord.ButtonStyle.success, custom_id="verify:start")
    async def start(self, interaction: discord.Interaction, _):
        await begin(interaction)


async def post_panel(channel: discord.abc.Messageable):
    config = settings.get("verify")
    await channel.send(embed=style.embed(config["panel_title"][:250] or None, config["panel_text"] or None), view=PanelView())


class Verify(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.importing = False

    async def cog_load(self):
        self.panel = PanelView()
        self.bot.add_view(self.panel)

    async def cog_unload(self):
        self.panel.stop()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        try:
            link = await roblox.linked_account(member.guild.id, member.id)
        except roblox.ERRORS as e:
            print(f"[verify] couldn't look up {member} on joining: {e}")
            link = None
        if link:  # already verified
            await update_member(self.bot, member, *link)
            return
        role = member.guild.get_role(int(settings.get("verify")["unverified_role_id"] or 0))
        if role:
            try:
                await member.add_roles(role, reason="Not verified yet")
            except discord.HTTPException as e:
                print(f"[verify] couldn't give {member} the unverified role: {e}")

    @app_commands.command(name="verify", description="Link your Roblox account, or update your roles")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(2, 30)
    async def verify(self, interaction: discord.Interaction):
        await begin(interaction)

    @app_commands.command(name="whois", description="Match a Discord member with their Roblox account")
    @app_commands.describe(member="Someone in the server", roblox_user="Or a Roblox username")
    @app_commands.rename(roblox_user="roblox")
    @perms.staff_only()
    async def whois(self, interaction: discord.Interaction, member: discord.User | None = None, roblox_user: str | None = None):
        await interaction.response.defer(ephemeral=True)
        try:
            if roblox_user:
                found = await roblox.find_user(roblox_user)
                if not found:
                    return await interaction.followup.send("There's no Roblox account with that username.", ephemeral=True)
                discord_id = links.owner(found[0])
            else:
                discord_id = (member or interaction.user).id
                found = await roblox.linked_account(interaction.guild_id, discord_id)
        except roblox.ERRORS as e:
            return await interaction.followup.send(f"That didn't work, try again in a minute. ({e})", ephemeral=True)
        e = style.embed("Who is this?", section=SECTION)
        e.add_field(name="Discord", value=f"<@{discord_id}> (`{discord_id}`)" if discord_id else "Nobody has verified as them")
        e.add_field(name="Roblox", value=f"[{found[1]}](https://www.roblox.com/users/{found[0]}/profile) (`{found[0]}`)"
                    if found else "Not verified")
        await interaction.followup.send(embed=e, ephemeral=True)

    group = app_commands.Group(name="verification", description="Look after Roblox verification", guild_only=True)

    @group.command(name="panel", description="Post the message with the Verify button")
    @app_commands.describe(channel="Where to post it (here if left blank)")
    @perms.management_only()
    async def panel_command(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        channel = channel or interaction.channel
        try:
            await post_panel(channel)
        except discord.HTTPException as e:
            return await interaction.response.send_message(f"I couldn't post there: {e.text or e}", ephemeral=True)
        await interaction.response.send_message(f"Posted in {channel.mention}.", ephemeral=True)

    @group.command(name="unlink", description="Remove someone's Roblox link")
    @perms.management_only()
    async def unlink(self, interaction: discord.Interaction, member: discord.User):
        if not links.remove(member.id):
            return await interaction.response.send_message(f"{member.mention} hasn't verified with this bot.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        forget_cached(self.bot, member.id)
        await undo_member(interaction.guild, member.id)
        await interaction.followup.send(f"Unlinked {member.mention}.", ephemeral=True)
        e = style.embed("Roblox account unlinked", colour=style.RED, section=SECTION, log=True)
        e.add_field(name="Member", value=f"{member.mention} (`{member.id}`)")
        e.add_field(name="By", value=interaction.user.mention)
        await log(self.bot, e)

    @group.command(name="import", description="Copy everyone's Roblox link over from Bloxlink")
    @perms.management_only()
    async def import_links(self, interaction: discord.Interaction):
        if not roblox.BLOXLINK_KEY:
            return await interaction.response.send_message(
                "Add your Bloxlink server API key to `.env` as `BLOXLINK_API_KEY` and restart first.", ephemeral=True)
        if self.importing:
            return await interaction.response.send_message("An import is already running.", ephemeral=True)
        self.importing = True
        try:
            await interaction.response.send_message(
                "Copying links from Bloxlink, about one a second. I'll post in this channel when it's done. "
                "Keep Bloxlink in the server until then.", ephemeral=True)
            copied = missing = failed = in_a_row = 0
            stopped = ""
            for member in list(interaction.guild.members):
                if member.bot or links.find(member.id):
                    continue
                try:
                    found = await roblox.from_bloxlink(interaction.guild_id, member.id)
                    in_a_row = 0
                    if found and links.owner(found[0]) is None:
                        links.save(member.id, *found, "bloxlink")
                        copied += 1
                    else:
                        missing += 1
                except roblox.ERRORS as e:
                    failed, in_a_row = failed + 1, in_a_row + 1
                    print(f"[verify] import, {member}: {e}")
                    if in_a_row == 5:  # most likely out of Bloxlink's allowance for now
                        stopped = f"\nBloxlink stopped answering, so I stopped early ({e}). Run it again later to carry on."
                        break
                await asyncio.sleep(1)
        finally:
            self.importing = False
        text = (f"{interaction.user.mention} Bloxlink import: **{copied}** copied, **{missing}** not verified there, "
                f"**{failed}** failed.{stopped}")
        try:
            await interaction.channel.send(text)  # a big import outlasts the 15 minutes Discord allows for replies
        except discord.HTTPException:
            print(f"[verify] {text}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Verify(bot))
