import discord
from discord.ext import commands
from discord import ui
import os
from dotenv import load_dotenv
from datetime import datetime

load_dotenv()

ADMIN_PANEL_CHANNEL_ID = int(os.getenv("ADMIN_PANEL_CHANNEL_ID"))
ERGEBNIS_CHANNEL_ID = int(os.getenv("ERGEBNIS_CHANNEL_ID"))
PING_ROLE_ID = int(os.getenv("PING_ROLE_ID"))
HEADER_IMAGE_URL = os.getenv("HEADER_IMAGE_URL")

anmeldungen = {
    "komme": [],
    "spaeter": [],
    "nicht": [],
    "offen": []
}

class BesprechungModal(ui.Modal, title="📢 Besprechung einberufen"):
    datum = ui.TextInput(label="Datum (TT.MM.JJJJ)", placeholder="05.08.2025")
    uhrzeit = ui.TextInput(label="Uhrzeit (HH:MM)", placeholder="20:15")
    thema = ui.TextInput(label="Thema", placeholder="z. B. Teammeeting")

    async def on_submit(self, interaction: discord.Interaction):
        try:
            termin_str = f"{self.datum.value} {self.uhrzeit.value}"
            termin = datetime.strptime(termin_str, "%d.%m.%Y %H:%M")
        except ValueError:
            return await interaction.response.send_message("❌ Ungültiges Datum oder Uhrzeit.", ephemeral=True)

        countdown = f"<t:{int(termin.timestamp())}:R>"
        role = interaction.guild.get_role(PING_ROLE_ID)
        if not role:
            return await interaction.response.send_message("❌ Rolle nicht gefunden.", ephemeral=True)

        for liste in anmeldungen.values():
            liste.clear()
        for member in role.members:
            anmeldungen["offen"].append(member.mention)

        embed = discord.Embed(
            title="📅 Aufstellung",
            description=f"**Heute ({self.datum.value}) um {self.uhrzeit.value} Uhr**\n\n"
                        f"**Thema:** {self.thema.value}\n"
                        f"**Beginn in:** {countdown}",
            color=discord.Color.orange()
        )
        embed.add_field(name="✅ Wird erscheinen (0)", value="-", inline=False)
        embed.add_field(name="❌ Kommt nicht (0)", value="-", inline=False)
        embed.add_field(name="⏰ Kommt später (0)", value="-", inline=False)
        embed.add_field(name=f"❔ Nicht abgestimmt ({len(anmeldungen['offen'])})", value="\n".join(anmeldungen["offen"]), inline=False)
        embed.set_footer(text=f"Erstellt von {interaction.user.display_name}")

        if HEADER_IMAGE_URL:
            embed.set_image(url=HEADER_IMAGE_URL)

        ergebnis_channel = interaction.client.get_channel(ERGEBNIS_CHANNEL_ID)
        if ergebnis_channel:
            await ergebnis_channel.send(role.mention)
            await ergebnis_channel.send(embed=embed, view=AnmeldungView())

        await interaction.response.send_message("✅ Besprechung erstellt!", ephemeral=True)


class AdminPanelView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="📢 Besprechung einberufen", style=discord.ButtonStyle.primary, custom_id="admin_besprechung")
    async def besprechung(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BesprechungModal())


class AnmeldungView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="✅ Komme", style=discord.ButtonStyle.success, custom_id="anmeldung_komme")
    async def komme(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update(interaction, "komme")

    @ui.button(label="⏰ Komme später", style=discord.ButtonStyle.secondary, custom_id="anmeldung_spaeter")
    async def spaeter(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update(interaction, "spaeter")

    @ui.button(label="❌ Komme nicht", style=discord.ButtonStyle.danger, custom_id="anmeldung_nicht")
    async def nicht(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.update(interaction, "nicht")

    async def update(self, interaction: discord.Interaction, choice: str):
        for liste in anmeldungen.values():
            if interaction.user.mention in liste:
                liste.remove(interaction.user.mention)

        anmeldungen[choice].append(interaction.user.mention)

        ergebnis_channel = interaction.client.get_channel(ERGEBNIS_CHANNEL_ID)
        async for msg in ergebnis_channel.history(limit=10):
            if msg.author == interaction.client.user and msg.embeds:
                embed = msg.embeds[0]
                embed.set_field_at(0, name=f"✅ Wird erscheinen ({len(anmeldungen['komme'])})", value="\n".join(anmeldungen["komme"]) or "-", inline=False)
                embed.set_field_at(1, name=f"❌ Kommt nicht ({len(anmeldungen['nicht'])})", value="\n".join(anmeldungen["nicht"]) or "-", inline=False)
                embed.set_field_at(2, name=f"⏰ Kommt später ({len(anmeldungen['spaeter'])})", value="\n".join(anmeldungen["spaeter"]) or "-", inline=False)

                abgestimmt = anmeldungen["komme"] + anmeldungen["spaeter"] + anmeldungen["nicht"]
                anmeldungen["offen"] = [m for m in anmeldungen["offen"] if m not in abgestimmt]
                embed.set_field_at(3, name=f"❔ Nicht abgestimmt ({len(anmeldungen['offen'])})", value="\n".join(anmeldungen["offen"]) or "-", inline=False)

                await msg.edit(embed=embed, view=AnmeldungView())
                break

        await interaction.response.send_message("✅ Deine Auswahl wurde gespeichert!", ephemeral=True)


class AdminPanel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print("✅ AdminPanel geladen")
        self.bot.add_view(AdminPanelView())
        self.bot.add_view(AnmeldungView())

        channel = self.bot.get_channel(ADMIN_PANEL_CHANNEL_ID)
        if channel:
            async for msg in channel.history(limit=10):
                if msg.author == self.bot.user and msg.embeds:
                    print("⚙️ Admin-Panel existiert bereits.")
                    return

            embed = discord.Embed(
                title="⚙️ Admin-Panel",
                description="Hier können Besprechungen einberufen werden.",
                color=discord.Color.dark_blue()
            )
            await channel.send(embed=embed, view=AdminPanelView())
            print("📢 Admin-Panel gesendet.")


async def setup(bot):
    await bot.add_cog(AdminPanel(bot))
