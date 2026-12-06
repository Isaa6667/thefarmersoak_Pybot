import os
import discord
from discord import app_commands
from discord.ext import commands

EMBED_COLOUR = discord.Colour(0x355E3B)

# Channel the embed is posted to when no channel is given in the command.
# Set INFO_CHANNEL_ID in your .env file.
INFO_CHANNEL_ID = int(os.getenv("INFO_CHANNEL_ID", "0"))


def doc(file_id: str) -> str:
    return f"https://docs.google.com/document/d/{file_id}/view"


# Each section becomes one field in the embed.
# Every document is (name, link, short description).
DOCUMENTS = {
    "Staff Handbook (all staff must read)": [
        (
            "Staff Guidelines",
            doc("1pRmpLE99w76h0YiDqOknVQpi1gIaHOjQYreekDwUKRs"),
            "How we serve customers, take orders, deal with complaints and follow fire procedures, "
            "plus the greeting and service scripts.",
        ),
        (
            "Staff Policies",
            doc("1AK8U0RDamJpousAkznkBXJnRkRs_1u3qYunRg6fK6E4"),
            "The rules every member of staff follows, including conduct, Discord use, activity, "
            "leave of absence, use of staff powers and confidentiality.",
        ),
        (
            "Shift Hosting & Formats",
            doc("1bCyVNtiS58X3xV6fBOb73J6w5uwzIa3N5u6YQwlbP4w"),
            "What hosts need to do during a shift and the four approved announcement formats "
            "for the Shifts channel.",
        ),
    ],
    "Discipline & Moderation": [
        (
            "Disciplinary Procedure",
            doc("1Sy5V_8KktnKQ3PlXAhJTi88NKST7PpcNeUcGMfSJe64"),
            "How disciplinary cases are handled, the levels of action from verbal warning to "
            "termination, and how to appeal.",
        ),
        (
            "Disciplinary Notice",
            doc("1E8L1FUyQZkkjv-HpFtm87UT8eHcI0U1DfZpxXuYH3Yk"),
            "The form Management fills in whenever formal disciplinary action is taken.",
        ),
        (
            "Game Moderation Policy",
            doc("1ZCaF5KDaTKcZBzq_vQGT9tee32Wr4PHgHJTl9UY6asY"),
            "Who can moderate players, the steps from warning to game ban, how to deal with "
            "exploiters and how to log moderation actions.",
        ),
    ],
    "Premises Documents (roleplay)": [
        (
            "Premises Licence",
            doc("1F54xUAMQONk21JuG_p-vxBy3R5aaBE88wTrRLRavJ9w"),
            "What the pub is licensed to do, its permitted hours and the conditions it must follow.",
        ),
        (
            "Food Hygiene Rating Certificate",
            doc("17Ni20ThERHHejP1z2KAUW5UzkrvAIn6g8ayAhp6Sd2s"),
            "The pub's food hygiene rating of 5 (Very Good).",
        ),
        (
            "Fire Risk Assessment",
            doc("1LcfLMbdfMLOsLaht8nFK91puefo-yPa6k0tiwDKoDoY"),
            "Fire hazards, safety measures and the evacuation procedure every member of staff "
            "must follow.",
        ),
        (
            "Public Liability Insurance",
            doc("1on4VHQgkibjIiuTjr-fb4jZOWI8tBLTUHNvZAOU91ao"),
            "What the pub's insurance covers and how a claim is made.",
        ),
    ],
    "Recognition": [
        (
            "Staff Member of the Month Certificate",
            doc("1rl-S1mQUztR9O-hF87nh3hFdlxuVoDVGbPX0ThzTQ2g"),
            "The certificate awarded each month to a member of staff who has gone above and beyond.",
        ),
    ],
}


def is_management():
    async def predicate(interaction: discord.Interaction):
        role_id = int(os.getenv("MANAGEMENT_ROLE_ID", "0"))
        if not role_id:
            raise app_commands.CheckFailure("Management role has not been configured.")
        if not any(role.id == role_id for role in interaction.user.roles):
            raise app_commands.CheckFailure("Only Management can use this command.")
        return True
    return app_commands.check(predicate)


def build_documents_embed() -> discord.Embed:
    embed = discord.Embed(
        title="The Farmers Oak | Documents",
        description=(
            "Below you will find every official document for The Farmers Oak, sorted by section. "
            "Click a document's name to open it.\n\n"
            "All staff must read the Staff Handbook documents before working their first shift, "
            "and should check back regularly as documents are updated. The Premises Documents "
            "are part of the roleplay and are not real licences or certificates."
        ),
        colour=EMBED_COLOUR,
    )

    for section, docs in DOCUMENTS.items():
        lines = [f"**[{name}]({url})**\n{description}" for name, url, description in docs]
        embed.add_field(name=section, value="\n\n".join(lines), inline=False)

    embed.add_field(
        name="Access & Questions",
        value=(
            "Documents can be viewed but not downloaded, copied or printed. They must not be "
            "shared outside the staff team.\n\n"
            "If a link does not open, or you have a question about any document, please contact "
            "a member of Management."
        ),
        inline=False,
    )
    embed.set_footer(text="The Farmers Oak | Country Pub & Kitchen")
    return embed


class Documents(commands.GroupCog, group_name="documents", group_description="Farmers Oak document links"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="post", description="Post the documents embed in the information channel")
    @app_commands.describe(channel="Channel to post in (defaults to the information channel)")
    @is_management()
    async def post(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        target = channel or interaction.client.get_channel(INFO_CHANNEL_ID)
        if target is None:
            await interaction.response.send_message(
                "No channel found. Pick a channel in the command or set INFO_CHANNEL_ID in the .env file.",
                ephemeral=True,
            )
            return

        try:
            await target.send(embed=build_documents_embed())
        except discord.Forbidden:
            await interaction.response.send_message(
                f"I don't have permission to send messages in {target.mention}.", ephemeral=True
            )
            return

        await interaction.response.send_message(f"Documents posted in {target.mention}.", ephemeral=True)

    @app_commands.command(name="list", description="Show the document links just to you")
    async def list_documents(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=build_documents_embed(), ephemeral=True)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            message = str(error) or "You can't use this command."
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
            return
        raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Documents(bot))
