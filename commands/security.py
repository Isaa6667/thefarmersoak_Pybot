"""
Server security: message filters, raids, and staff accounts gone rogue.

/security status              moderators: what's on and what it's done lately
/security raidmode            moderators: kick everyone who joins, until it's turned off
/security lock, unlock        moderators: stop members talking in a channel
/security purge               moderators: delete recent messages in this channel

What it watches for:
  messages    spam, too many mentions, invites to other servers, links, blocked words
  joins       a rush of new members (a raid), very new accounts, bots nobody trusted added
  staff       someone banning, kicking or deleting lots of things quickly loses their roles

It starts in TEST MODE, where it only reports what it would have done. Settings are in config.json
under "security", or on the dashboard, and apply straight away.
"""
import re
import time
from collections import defaultdict, deque
from datetime import timedelta
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands

import jsonfile
import perms
import settings
import style
from commands.moderation import add_case
from commands.tickets import is_ticket_channel

DATA_FILE = "security_data.json"
SECTION = "Security"
KEEP_EVENTS = 200

INVITE = re.compile(r"(?:discord(?:app)?\.com/invite|discord\.gg|dsc\.gg)/+([\w-]+)", re.I)
LINK = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]]+", re.I)

Action = discord.AuditLogAction
DANGEROUS = {
    Action.ban: "bans", Action.kick: "kicks", Action.channel_delete: "channel deletions",
    Action.role_delete: "role deletions", Action.webhook_create: "webhooks made", Action.webhook_delete: "webhook deletions",
}


def load() -> dict:
    return jsonfile.load(DATA_FILE, {"events": [], "locked": {}})


def hosts(text: str) -> list[str]:
    out = []
    for link in LINK.findall(text):
        try:
            host = urlsplit(link if "://" in link else f"https://{link}").hostname
        except ValueError:
            host = None
        out.append((host or "?").lower().removeprefix("www."))
    return out


def domain_allowed(host: str, allowed: list[str]) -> bool:
    return any(host == d or host.endswith(f".{d}") for d in allowed)


def blocked_word(text: str, words: list[str]) -> str | None:
    return next((w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.I)), None)


def problems(bot) -> list[str]:
    """shown in /system status and on the dashboard"""
    config, out = settings.get("security"), []
    if not config["enabled"]:
        out.append("Security is switched off")
    elif config["test_mode"]:
        out.append("Security is in test mode, so it only reports things and nothing is protected")
    if not bot.intents.message_content:
        out.append("Message Content intent is off, so links, invites and blocked words aren't checked")
    for guild in bot.guilds:
        have = guild.me.guild_permissions
        need = {"Manage Messages": have.manage_messages, "Timeout Members": have.moderate_members, "Kick Members": have.kick_members,
                "Manage Roles": have.manage_roles, "View Audit Log": have.view_audit_log, "Manage Channels": have.manage_channels}
        missing = [name for name, ok in need.items() if not ok]
        if missing and not have.administrator:
            out.append(f"Missing permissions in {guild.name}: {', '.join(missing)}")
    return out


@app_commands.guild_only()
class Security(commands.GroupCog, group_name="security", group_description="Protect the server"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.messages: dict[int, deque] = defaultdict(deque)      # member -> their recent messages
        self.joins: deque = deque()                               # recent (time, member)
        self.staff_actions: dict[int, deque] = defaultdict(deque)  # staff member -> recent dangerous actions
        self.punished: dict[int, tuple[float, bool]] = {}         # (when, for spam?), so one burst is only dealt with once
        self.raid_until = 0.0
        self.invites: dict[str, tuple[float, int | None]] = {}    # invite code -> (when, which server)

    async def cog_load(self):
        config = settings.get("security")
        if config["enabled"] and config["test_mode"]:
            print("!! Security is in TEST MODE: it reports what it would do, but doesn't act. Turn test mode off on the dashboard.")

    # ---------------- reporting
    async def report(self, guild: discord.Guild, title: str, details: str, user=None, colour=style.RED, test: bool = False,
                     ping: bool = False):
        if test:
            title = f"Test mode | {title}"
        data = load()
        data["events"].append({"at": int(time.time()), "title": title, "details": details[:500],
                               "user_id": user.id if user else None, "user_name": str(user) if user else ""})
        data["events"] = data["events"][-KEEP_EVENTS:]
        jsonfile.save(DATA_FILE, data)

        channel_id = settings.get("security")["log_channel_id"] or settings.number("MOD_LOG_CHANNEL_ID")
        channel = guild.get_channel(int(channel_id or 0))
        if channel is None:
            print(f"[security] {title}: {details}")
            return
        e = style.embed(title[:250], details[:4000], colour=style.AMBER if test else colour, section=SECTION, log=True)
        if user:
            e.add_field(name="Who", value=f"<@{user.id}> (`{user.id}`)")
        content = None
        if ping and not test:
            content = " ".join([f"<@&{r}>" for r in perms.landlord_roles()] or [f"<@{guild.owner_id}>"])
        try:
            await channel.send(content, embed=e, allowed_mentions=discord.AllowedMentions(roles=True, users=True))
        except discord.HTTPException as err:
            print(f"[security] couldn't post in the log channel ({err}). {title}: {details}")

    # ---------------- messages
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        await self.check_message(message, new=True)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.content != after.content:
            await self.check_message(after, new=False)

    async def check_message(self, message: discord.Message, new: bool):
        member = message.author
        if message.guild is None or member.bot or message.webhook_id or not isinstance(member, discord.Member):
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        config = settings.get("security")
        if not config["enabled"]:
            return
        channel_ids = {str(message.channel.id), str(getattr(message.channel, "parent_id", None))}
        if channel_ids & set(config["ignored_channel_ids"]):
            return
        if perms.is_mod(member) or perms.has_any(member, {int(r) for r in config["trusted_role_ids"]}):
            return
        if is_ticket_channel(message.channel):
            return

        reason, spam = await self.message_problem(message, config, new)
        if not reason:
            return
        now, test = time.monotonic(), config["test_mode"]
        last, last_spam = self.punished.get(member.id, (-1000, False))
        recent = now - last < 15 and (last_spam or not spam)  # a blocked link doesn't excuse spam right after it
        doomed = [message]
        if spam:
            doomed = [m for _, m in self.messages.pop(member.id, [])]
        if not test:
            await self.delete(doomed)
        if recent:
            return  # already dealt with, this is the rest of the same burst
        self.punished[member.id] = (now, spam)
        self.punished = {k: v for k, v in self.punished.items() if now - v[0] < 60}

        done = "Would have deleted" if test else "Deleted"
        details = f"{reason} in {message.channel.mention}. {done} {len(doomed)} message{'s' if len(doomed) != 1 else ''}."
        minutes = config["timeout_minutes"] if spam else 0
        if minutes:
            if test:
                details += f" Would have timed them out for {minutes} minutes."
            else:
                try:
                    await member.timeout(timedelta(minutes=minutes), reason=f"Security: {reason}")
                    case = add_case(message.guild.id, "Timeout", member, self.bot.user, f"Security: {reason}",
                                    {"duration_seconds": minutes * 60})
                    details += f" Timed out for {minutes} minutes, case #{case}."
                except discord.HTTPException as e:
                    details += f" Couldn't time them out ({e.text or e})."
        elif not test:
            try:
                await message.channel.send(f"{member.mention} that message isn't allowed here: {reason.lower()}.", delete_after=8)
            except discord.HTTPException:
                pass
        if message.content:
            details += f"\n>>> {discord.utils.escape_markdown(message.content[:300])}"
        await self.report(message.guild, reason, details, member, test=test)

    async def message_problem(self, message: discord.Message, config: dict, new: bool) -> tuple[str | None, bool]:
        """(what's wrong with it, whether it counts as spam)"""
        if new and config["spam_messages"]:
            now = time.monotonic()
            if len(self.messages) > 2000:  # forget people who've gone quiet
                self.messages = defaultdict(deque, {k: q for k, q in self.messages.items() if q and now - q[-1][0] < 60})
            recent = self.messages[message.author.id]
            recent.append((now, message))
            while recent and now - recent[0][0] > config["spam_seconds"]:
                recent.popleft()
            if len(recent) >= config["spam_messages"]:
                return "Spam", True
        if config["max_mentions"]:
            count = len({u.id for u in message.mentions if not u.bot}) + len(message.role_mentions)
            if count > config["max_mentions"]:
                return "Too many mentions", True
        text = message.content
        if not text:
            return None, False
        if config["block_invites"]:
            for code in dict.fromkeys(INVITE.findall(text)):
                if await self.invite_server(code) != message.guild.id:
                    return "Invite to another server", False
        if config["block_links"]:
            bad = next((h for h in hosts(INVITE.sub("", text)) if not domain_allowed(h, config["allowed_domains"])), None)
            if bad:
                return "Link", False
        if blocked_word(text, config["blocked_words"]):
            return "Blocked word", False
        return None, False

    async def invite_server(self, code: str) -> int | None:
        """which server an invite is for. None if it's dead or can't be checked."""
        cached = self.invites.get(code)
        if cached and time.monotonic() - cached[0] < 600:
            return cached[1]
        try:
            invite = await self.bot.fetch_invite(code, with_counts=False)
            server = invite.guild.id if invite.guild else None
        except (discord.HTTPException, ValueError):
            server = None
        if len(self.invites) > 500:
            self.invites.clear()
        self.invites[code] = (time.monotonic(), server)
        return server

    async def delete(self, messages: list[discord.Message]):
        for m in messages:
            try:
                await m.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                print(f"[security] couldn't delete a message in {m.channel}: {e}")
                return

    # ---------------- joins
    async def kick(self, member: discord.Member, why: str) -> bool:
        try:
            await member.kick(reason=f"Security: {why}")
            return True
        except discord.HTTPException as e:
            print(f"[security] couldn't kick {member}: {e}")
            return False

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        config = settings.get("security")
        if not config["enabled"] or member.bot:  # bots are checked in on_audit_log_entry_create
            return
        test, now = config["test_mode"], time.monotonic()

        if self.raid_until > now:
            if not test:
                await self.kick(member, "raid mode")
            return
        self.joins.append((now, member))
        while self.joins and now - self.joins[0][0] > config["raid_seconds"]:
            self.joins.popleft()
        if config["raid_joins"] and len(self.joins) >= config["raid_joins"]:
            self.raid_until = now + config["raid_minutes"] * 60
            wave = [m for _, m in self.joins]
            self.joins.clear()
            kicked = 0 if test else sum([await self.kick(m, "part of a raid") for m in wave])
            what = f"would have kicked all {len(wave)}" if test else f"kicked {kicked} of them"
            await self.report(member.guild, "Raid", (
                f"{len(wave)} people joined within {config['raid_seconds']} seconds, so I {what}. "
                f"New joins {'would be' if test else 'are'} kicked for {config['raid_minutes']} minutes. "
                "`/security raidmode` turns that off early."), test=test, ping=True)
            return

        days = config["min_account_days"]
        age = discord.utils.utcnow() - member.created_at
        if days and age < timedelta(days=days):
            done = not test and await self.kick(member, f"account is under {days} days old")
            await self.report(member.guild, "New account", f"Their account is {age.days} days old, under the {days} day minimum. "
                              + ("Kicked." if done else "Would have been kicked." if test else "I couldn't kick them."),
                              member, test=test)

    # ---------------- staff
    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        config, guild = settings.get("security"), entry.guild
        if not config["enabled"] or entry.user_id in (None, self.bot.user.id, guild.owner_id):
            return
        test = config["test_mode"]
        who = guild.get_member(entry.user_id)

        if entry.action is Action.bot_add:
            if not config["block_bots"] or (who and perms.is_landlord(who)):
                return
            target, done = entry.target, False
            if target and not test:
                try:
                    await guild.kick(discord.Object(target.id), reason="Security: added by someone who isn't a Landlord")
                    done = True
                except discord.HTTPException as e:
                    print(f"[security] couldn't kick the bot {target}: {e}")
            result = "Would have been kicked." if test else "Kicked." if done else "I couldn't kick it, check it yourself."
            await self.report(guild, "Bot added", f"<@{entry.user_id}> added the bot {target}. {result} "
                              "Only Landlords can add bots.", target, test=test, ping=True)
            return

        if entry.action not in DANGEROUS or not config["nuke_actions"]:
            return
        if who and perms.has_any(who, {int(r) for r in config["nuke_trusted_role_ids"]}):
            return
        now = time.monotonic()
        recent = self.staff_actions[entry.user_id]
        recent.append((now, DANGEROUS[entry.action]))
        while recent and now - recent[0][0] > config["nuke_seconds"]:
            recent.popleft()
        if len(recent) < config["nuke_actions"]:
            return
        counts = defaultdict(int)
        for _, name in recent:
            counts[name] += 1
        recent.clear()
        summary = ", ".join(f"{n} {name}" for name, n in counts.items())
        await self.report(guild, "Rogue staff account", f"<@{entry.user_id}> did this within {config['nuke_seconds']} seconds: {summary}. "
                          + await self.stop_staff(guild, who, test), who, test=test, ping=True)

    async def stop_staff(self, guild: discord.Guild, who: discord.Member | None, test: bool) -> str:
        if who is None:
            return "They've already left the server."
        if test:
            return "Would have been " + ("kicked." if who.bot else "stripped of their roles.")
        if who.bot:  # a bot's own role can't be taken off it
            return "Kicked it." if await self.kick(who, "deleting or banning in bulk") else \
                "**I couldn't kick it.** Remove it now, and move my role above its role."
        ours = guild.me.top_role
        roles = [r for r in who.roles if not r.is_default() and not r.managed and r < ours]
        stuck = [r.name for r in who.roles if not r.is_default() and r not in roles]
        try:
            if roles:
                await who.remove_roles(*roles, reason="Security: deleting or banning in bulk")
        except discord.HTTPException as e:
            return f"**I couldn't take their roles off ({e.text or e}).** Do it by hand now."
        text = f"Took off: {', '.join(r.name for r in roles) or 'nothing'}."
        if stuck:
            text += f" **They still have {', '.join(stuck)}**, which I can't remove. Move my role higher."
        return text

    # ---------------- commands
    @app_commands.command(name="status", description="What security is doing")
    @perms.mod_only()
    async def status(self, interaction: discord.Interaction):
        config = settings.get("security")
        state = "Off" if not config["enabled"] else "Test mode, only reporting" if config["test_mode"] else "On"
        e = style.embed("Security", section=SECTION, colour=style.SUCCESS if state == "On" else style.AMBER)
        e.add_field(name="State", value=state)
        e.add_field(name="Raid mode", value="On" if self.raid_until > time.monotonic() else "Off")
        issues = problems(self.bot)
        if issues:
            e.add_field(name="Needs attention", value="\n".join(issues)[:1024], inline=False)
        events = load()["events"][-8:]
        e.add_field(name="Lately", value="\n".join(f"<t:{x['at']}:R> {x['title']}" + (f", <@{x['user_id']}>" if x["user_id"] else "")
                                                   for x in reversed(events))[:1024] or "Nothing yet.", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    def set_raid_mode(self, on: bool, minutes: int = 0):
        self.raid_until = time.monotonic() + minutes * 60 if on else 0.0
        self.joins.clear()

    @app_commands.command(name="raidmode", description="Kick everyone who joins for a while, or stop doing that")
    @app_commands.describe(on="On or off", minutes="How long for (60 if left blank)")
    @perms.mod_only()
    async def raidmode(self, interaction: discord.Interaction, on: bool, minutes: app_commands.Range[int, 1, 1440] = 60):
        config = settings.get("security")
        self.set_raid_mode(on, minutes)
        text = f"Raid mode is on for {minutes} minutes. Anyone who joins is kicked." if on else "Raid mode is off."
        if on and (not config["enabled"] or config["test_mode"]):
            text = "Security is off or in test mode, so nobody would be kicked. Change that on the dashboard first."
            self.set_raid_mode(False)
        await interaction.response.send_message(text, ephemeral=True)
        await self.report(interaction.guild, "Raid mode", text, interaction.user, colour=style.AMBER)

    @app_commands.command(name="lock", description="Stop members talking in a channel")
    @perms.mod_only()
    async def lock(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None, reason: str = "No reason given"):
        channel = channel or interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return await interaction.response.send_message("Pick a text channel.", ephemeral=True)
        data = load()
        if str(channel.id) in data["locked"]:
            return await interaction.response.send_message("That channel is already locked.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        everyone = interaction.guild.default_role
        perm = channel.overwrites_for(everyone)
        was = perm.send_messages
        perm.send_messages = False
        try:
            await channel.set_permissions(everyone, overwrite=perm, reason=f"Locked by {interaction.user}: {reason}")
        except discord.HTTPException as e:
            return await interaction.followup.send(f"I couldn't lock it: {e.text or e}", ephemeral=True)
        data = load()
        data["locked"][str(channel.id)] = was  # put back exactly as it was when it's unlocked
        jsonfile.save(DATA_FILE, data)
        await interaction.followup.send(f"Locked {channel.mention}. Roles with their own Send Messages permission there can still talk.",
                                        ephemeral=True)
        await self.report(interaction.guild, "Channel locked", f"{channel.mention}: {reason}", interaction.user, colour=style.AMBER)

    @app_commands.command(name="unlock", description="Let members talk in a channel again")
    @perms.mod_only()
    async def unlock(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        channel = channel or interaction.channel
        if str(channel.id) not in load()["locked"]:
            return await interaction.response.send_message("I haven't locked that channel.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        everyone = interaction.guild.default_role
        perm = channel.overwrites_for(everyone)
        perm.send_messages = load()["locked"][str(channel.id)]
        try:
            await channel.set_permissions(everyone, overwrite=None if perm.is_empty() else perm, reason=f"Unlocked by {interaction.user}")
        except discord.HTTPException as e:
            return await interaction.followup.send(f"I couldn't unlock it: {e.text or e}", ephemeral=True)
        data = load()
        data["locked"].pop(str(channel.id), None)
        jsonfile.save(DATA_FILE, data)
        await interaction.followup.send(f"Unlocked {channel.mention}.", ephemeral=True)
        await self.report(interaction.guild, "Channel unlocked", channel.mention, interaction.user, colour=style.SUCCESS)

    @app_commands.command(name="purge", description="Delete recent messages in this channel")
    @app_commands.describe(amount="How many to look through", member="Only theirs")
    @perms.mod_only()
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 200],
                    member: discord.User | None = None):
        await interaction.response.defer(ephemeral=True)
        try:
            gone = await interaction.channel.purge(
                limit=amount, check=lambda m: not m.pinned and (member is None or m.author.id == member.id),
                after=discord.utils.utcnow() - timedelta(days=14), oldest_first=False,  # Discord won't bulk delete older ones
                reason=f"Purged by {interaction.user}")
        except discord.HTTPException as e:
            return await interaction.followup.send(f"I couldn't delete those: {e.text or e}", ephemeral=True)
        await interaction.followup.send(f"Deleted {len(gone)} messages. Pinned ones are kept.", ephemeral=True)
        await self.report(interaction.guild, "Messages purged", f"{len(gone)} in {interaction.channel.mention}"
                          + (f", all from {member.mention}" if member else ""), interaction.user, colour=style.AMBER)


async def setup(bot: commands.Bot):
    await bot.add_cog(Security(bot))
