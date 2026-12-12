import discord
from discord import app_commands
from discord.ext import commands

EMBED_COLOUR = discord.Colour(0x355E3B)

class TrainingSystem(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    training_group = app_commands.Group(name="training", description="Staff training system and study commands")

    @training_group.command(name="manual", description="View the staff training manual and reference guide")
    async def manual(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="The Farmers Oak | Staff Training Manual",
            description=(
                "Everything you need to know for the training quiz.\n\n"
                "**1. Fire Procedure:** Evacuate immediately via the nearest fire exit and gather at the assembly point.\n"
                "**2. Unhappy Customers:** Remain calm, apologize sincerely, and fetch a manager if necessary.\n"
                "**3. Food Service Order:** Drinks first, starters second, mains third, and clear plates between courses.\n"
                "**4. Weekly Shifts:** Staff must attend a minimum of 4 shifts per week.\n"
                "**5. Dietary Requirements:** Always check with the kitchen and note allergies clearly on the POS.\n"
                "**6. Reporting Issues:** Report all maintenance or staff issues directly to Management.\n"
                "**7. Arrival Time:** Join voice/shift channels at least 10 minutes before start time.\n"
                "**8. Customer Communication:** Always use polite, welcoming language and professional tone.\n"
                "**9. POS System Code:** The POS pin is 1001.\n"
                "**10. Pub Landlords:** Refer to the server pins or channel topics for current landlord names.\n"
                "**11. Training Sessions:** Staff must successfully attend both theory training and practical sessions."
            ),
            colour=EMBED_COLOUR
        )
        embed.set_footer(text="The Farmers Oak")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @training_group.command(name="info", description="View requirements for completing staff onboarding")
    async def info(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="The Farmers Oak | Staff Onboarding",
            description=(
                "Welcome to staff training. Here's what you need to get through:\n\n"
                "1. Management will send you the quiz (they use `/quiz`).\n"
                "2. Fill in both parts of the quiz.\n"
                "3. Come along to a theory session and a practical session.\n"
                "4. Management will look over everything and let you know.\n\n"
                "Have a read of `/training manual` before you start, all the answers are in there."
            ),
            colour=EMBED_COLOUR
        )
        embed.set_footer(text="The Farmers Oak")
        await interaction.response.send_message(embed=embed, ephemeral=True)

async def setup(bot):
    await bot.add_cog(TrainingSystem(bot))