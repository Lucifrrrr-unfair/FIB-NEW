import discord
from discord.ext import commands
from discord import app_commands, Interaction
import os
from dotenv import load_dotenv
from utils import init_welcome_db, set_welcome, get_welcome

load_dotenv()

def _parse_id_list(env_value: str | None) -> list[int]:
    """Hilfsfunktion, um kommagetrennte IDs sicher in int-Liste zu konvertieren."""
    if not env_value:
        return []
    ids = []
    for part in env_value.split(","):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    return ids

ADMIN_ROLE_IDS = _parse_id_list(os.getenv("ADMIN_ROLE_IDS"))
DEFAULT_ROLE_ID = int(os.getenv("DEFAULT_ROLE_ID", "0") or 0)


class WelcomeModal(discord.ui.Modal, title="Willkommensnachricht einstellen"):
    def __init__(self, interaction: Interaction):
        super().__init__()
        self.interaction = interaction

        self.welcome_text = discord.ui.TextInput(
            label="Willkommensnachricht",
            style=discord.TextStyle.paragraph,
            placeholder="Schreibe hier den Text für neue Mitglieder...",
            required=True,
            max_length=1000,
        )
        self.add_item(self.welcome_text)

    async def on_submit(self, interaction: Interaction):
        set_welcome(self.interaction.channel.id, self.welcome_text.value)
        await interaction.response.send_message(
            f"✅ Willkommensnachricht gespeichert für {self.interaction.channel.mention}:\n```{self.welcome_text.value}```",
            ephemeral=True,
        )


class Welcome(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_welcome_db()

    @app_commands.command(name="welcome", description="Willkommensnachricht einstellen oder ändern")
    async def welcome(self, interaction: Interaction):
        """Slash-Command zum Einstellen des Willkommens-Texts"""
        if not any(role.id in ADMIN_ROLE_IDS for role in interaction.user.roles):
            await interaction.response.send_message(
                "❌ Du hast keine Berechtigung für diesen Befehl.", ephemeral=True
            )
            return

        modal = WelcomeModal(interaction)
        await interaction.response.send_modal(modal)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        print(f"👤 Neues Mitglied beigetreten: {member.name}#{member.discriminator} ({member.id})")

        channel_id, welcome_text = get_welcome()
        if channel_id and welcome_text:
            channel = member.guild.get_channel(channel_id)
            if channel:
                try:
                    embed = discord.Embed(
                        title="🎉 Willkommen!",
                        description=f"{member.mention}\n\n{welcome_text}",
                        color=discord.Color.green(),
                    )
                    try:
                        embed.set_thumbnail(url=member.display_avatar.url)
                    except:
                        pass
                    await channel.send(embed=embed)
                    print(f"✅ Willkommensnachricht gesendet an {member.name}")
                except Exception as e:
                    print(f"❌ Fehler beim Senden der Willkommensnachricht: {e}")

        if DEFAULT_ROLE_ID:
            role = member.guild.get_role(DEFAULT_ROLE_ID)
            if role:
                try:
                    await member.add_roles(role, reason="Automatische Willkommensrolle")
                    print(f"✅ Rolle '{role.name}' an {member.name} vergeben.")
                except Exception as e:
                    print(f"❌ Fehler beim Vergeben der Rolle an {member.name}: {e}")
            else:
                print("❌ Zielrolle nicht gefunden oder ungültige ID.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Welcome(bot))
