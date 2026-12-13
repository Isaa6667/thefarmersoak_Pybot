"""
Discord roles that follow Roblox: the group rank, and the loyalty tier.

    /sync me             update your own roles now
    /sync member @user   update someone's roles (moderators)
    /sync all            update everyone (Management); also runs by itself every ROLE_SYNC_MINUTES

Set up in .env (each role can be one ID or a few separated by spaces):

    # Roblox group rank number = Discord role(s). People get the role(s) for their exact rank.
    ROLE_SYNC_GROUP=30:111111111111111111, 70:222222222222222222, 180:333333333333333333 444444444444444444
    # Loyalty tier = Discord role (optional)
    ROLE_SYNC_LOYALTY=Silver:555555555555555555, Gold:666666666666666666, Platinum:777777777777777777
    ROLE_SYNC_MINUTES=60

Only roles listed in those two settings are ever added or taken away. Anyone whose Roblox account
can't be found (not verified with Bloxlink and not linked with /staff roblox) is left alone.
The bot's own role has to be above these roles in Server Settings > Roles, or Discord won't let it.
"""
import asyncio
import time
import traceback

import discord
from discord import app_commands
from discord.ext import commands, tasks

import perms
import roblox
import settings
from commands.hr import roblox_account

GROUP_ID = settings.number("ROBLOX_GROUP_ID", 972666931)
EVERY = max(10, settings.number("ROLE_SYNC_MINUTES", 60))
ACCOUNT_CACHE = 6 * 3600  # remember who's who for 6 hours, so Bloxlink isn't asked every time


def parse(name: str) -> dict[str, set[int]]:
    """'30:111, Gold:222 333' -> {'30': {111}, 'Gold': {222, 333}}"""
    out: dict[str, set[int]] = {}
    for part in settings.text(name).split(","):
        if ":" not in part:
            continue
        key, roles = part.split(":", 1)
        ids = {int(r) for r in roles.split() if r.isdigit()}
        if key.strip() and ids:
            out.setdefault(key.strip().lower(), set()).update(ids)
    return out


BY_RANK = parse("ROLE_SYNC_GROUP")
BY_TIER = parse("ROLE_SYNC_LOYALTY")
MANAGED = set().union(*BY_RANK.values(), *BY_TIER.values()) if (BY_RANK or BY_TIER) else set()


async def group_rank(user_id: int) -> int:
    data = await roblox.request("GET", f"https://groups.roblox.com/v2/users/{user_id}/groups/roles", keyed=False) or {}
    for g in data.get("data", []):
        if int(g.get("group", {}).get("id", 0)) == GROUP_ID:
            return int(g.get("role", {}).get("rank", 0))
    return 0


async def loyalty_tier(user_id: int) -> str | None:
    if not BY_TIER:
        return None
    from commands import loyalty  # only needed when tier roles are set up
    points = await loyalty.balance(user_id)
    s = await loyalty.stats(user_id, points)
    tier, _ = loyalty.tier_for((await loyalty.meta())["tiers"], s["lifetime"])
    return tier["name"]


class RoleSync(commands.GroupCog, group_name="sync", group_description="Discord roles that follow Roblox"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.accounts: dict[int, tuple[float, dict | None]] = {}
        self.running = asyncio.Lock()
        self.last_run = None

    async def cog_load(self):
        if MANAGED:
            self.loop.change_interval(minutes=EVERY)
            self.loop.start()
        else:
            print("[sync] ROLE_SYNC_GROUP / ROLE_SYNC_LOYALTY aren't set, so role sync is off")

    async def cog_unload(self):
        self.loop.cancel()

    async def account(self, member: discord.Member, fresh: bool = False) -> dict | None:
        cached = self.accounts.get(member.id)
        if cached and not fresh and time.monotonic() - cached[0] < ACCOUNT_CACHE:
            return cached[1]
        found = await roblox_account(member.guild.id, member)
        self.accounts[member.id] = (time.monotonic(), found)
        return found

    async def wanted(self, member: discord.Member, fresh: bool = False) -> tuple[set[int] | None, str]:
        """the managed roles this member should have, and a line saying why. None = leave them alone."""
        acc = await self.account(member, fresh)
        if not acc:
            return None, "no Roblox account found (verify with Bloxlink)"
        rank = await group_rank(acc["id"])
        roles = set(BY_RANK.get(str(rank), set()))
        why = f"{acc['name']}: group rank {rank}"
        tier = await loyalty_tier(acc["id"])
        if tier:
            roles |= BY_TIER.get(tier.lower(), set())
            why += f", loyalty {tier}"
        return roles, why

    async def apply(self, member: discord.Member, fresh: bool = False) -> tuple[str, bool | None]:
        """(what happened, whether anything changed). None = skipped, no Roblox account."""
        if member.bot:
            return "bots are skipped", None
        roles, why = await self.wanted(member, fresh)
        if roles is None:
            return why, None
        guild = member.guild
        have = {r.id for r in member.roles}
        add = [guild.get_role(i) for i in roles - have if guild.get_role(i)]
        remove = [r for r in member.roles if r.id in MANAGED and r.id not in roles]
        if add:
            await member.add_roles(*add, reason=f"Role sync ({why})")
        if remove:
            await member.remove_roles(*remove, reason=f"Role sync ({why})")
        changes = [f"+{r.name}" for r in add] + [f"-{r.name}" for r in remove]
        return f"{why}. " + (", ".join(changes) if changes else "Already up to date."), bool(changes)

    async def sync_all(self, guild: discord.Guild) -> tuple[int, int, int]:
        """(changed, skipped, failed)"""
        changed = skipped = failed = 0
        async with self.running:
            for member in guild.members:
                if member.bot:
                    continue
                try:
                    _, did = await self.apply(member)
                    if did:
                        changed += 1
                    elif did is None:
                        skipped += 1
                except discord.Forbidden:
                    failed += 1
                except (discord.HTTPException, *roblox.ERRORS) as e:
                    failed += 1
                    print(f"[sync] {member}: {e}")
                await asyncio.sleep(0.5)  # go easy on Roblox, Bloxlink and Discord
            self.last_run = discord.utils.utcnow()
        return changed, skipped, failed

    @tasks.loop(minutes=60)
    async def loop(self):
        try:
            for guild in self.bot.guilds:
                changed, skipped, failed = await self.sync_all(guild)
                print(f"[sync] {guild.name}: {changed} changed, {skipped} not verified, {failed} failed")
        except Exception as e:  # an error escaping a loop stops it for good
            print(f"[sync] role sync failed, trying again next time: {type(e).__name__}: {e}")
            traceback.print_exception(e)

    @loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not MANAGED:
            return
        await asyncio.sleep(30)  # give them a moment to verify with Bloxlink
        try:
            await self.apply(member, fresh=True)
        except (discord.HTTPException, *roblox.ERRORS) as e:
            print(f"[sync] {member} on joining: {e}")

    async def run_one(self, interaction: discord.Interaction, member: discord.Member):
        if not MANAGED:
            await interaction.response.send_message("Role sync isn't set up yet: add ROLE_SYNC_GROUP to .env.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result, _ = await self.apply(member, fresh=True)
        except discord.Forbidden:
            result = "Discord wouldn't let me change those roles. Move the bot's role above them in Server Settings > Roles."
        except (discord.HTTPException, *roblox.ERRORS) as e:
            result = f"That didn't work, try again in a minute. ({e})"
        await interaction.followup.send(result, ephemeral=True)

    @app_commands.command(name="me", description="Update your roles from your Roblox group rank and loyalty tier")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 60)
    async def me(self, interaction: discord.Interaction):
        await self.run_one(interaction, interaction.user)

    @app_commands.command(name="member", description="Update someone's roles from Roblox")
    @perms.mod_only()
    async def member(self, interaction: discord.Interaction, member: discord.Member):
        await self.run_one(interaction, member)

    @app_commands.command(name="all", description="Update everyone's roles from Roblox now")
    @perms.management_only()
    async def everyone(self, interaction: discord.Interaction):
        if not MANAGED:
            await interaction.response.send_message("Role sync isn't set up yet: add ROLE_SYNC_GROUP to .env.", ephemeral=True)
            return
        if self.running.locked():
            await interaction.response.send_message("A sync is already running, give it a few minutes.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Syncing {interaction.guild.member_count} members, this takes a while. I'll post here when it's done.", ephemeral=True)
        changed, skipped, failed = await self.sync_all(interaction.guild)
        await interaction.followup.send(
            f"Role sync done: **{changed}** changed, **{skipped}** not verified with Bloxlink"
            + (f", **{failed}** failed (check the bot's role is above the synced roles)" if failed else "") + ".",
            ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(RoleSync(bot))
