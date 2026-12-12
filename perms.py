"""
Who counts as staff, a moderator or Management. Every command checks through here.

The roles come from .env. Each one can be a single role ID or a few separated by commas:

    STAFF_ROLE_ID=111111111111111111
    MOD_ROLE_ID=222222222222222222,333333333333333333
    MANAGEMENT_ROLE_ID=444444444444444444

Higher ranks get everything below them:
    Server admins (Administrator permission) > Management > Moderators > Staff
"""
import os

import discord
from discord import app_commands

import settings


def role_ids(name: str, fallback: str = "") -> set[int]:
    raw = settings.text(name) or fallback
    return {int(part) for part in raw.replace(" ", "").split(",") if part.isdigit()}


def management_roles() -> set[int]:
    return role_ids("MANAGEMENT_ROLE_ID")


def mod_roles() -> set[int]:
    return role_ids("MOD_ROLE_ID")


def staff_roles() -> set[int]:
    # BOOKINGS_STAFF_ROLE_ID is the old name, still read so older .env files keep working
    return role_ids("STAFF_ROLE_ID", os.getenv("BOOKINGS_STAFF_ROLE_ID", ""))


def has_any(member, ids: set[int]) -> bool:
    return any(role.id in ids for role in getattr(member, "roles", []))


def is_admin(member) -> bool:
    return isinstance(member, discord.Member) and member.guild_permissions.administrator


def is_management(member) -> bool:
    return is_admin(member) or has_any(member, management_roles())


def is_mod(member) -> bool:
    return is_management(member) or has_any(member, mod_roles())


def is_staff(member) -> bool:
    return is_mod(member) or has_any(member, staff_roles())


def _check(test, message: str):
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise app_commands.CheckFailure("That command only works in the server.")
        if not test(interaction.user):
            raise app_commands.CheckFailure(message)
        return True
    return app_commands.check(predicate)


def management_only():
    return _check(is_management, "Only Management can use that command.")


def mod_only():
    return _check(is_mod, "Only moderators can use that command.")


def staff_only():
    return _check(is_staff, "Only staff can use that command.")
