import json
import os
import traceback
import discord
from discord.ext import commands
from discord import app_commands, Interaction
from discord.ui import View, Button, Modal, TextInput, Select

PANEL_CHANNEL_ID = 1429246940394164274  
STATE_FILE = "./panel_message.json"   

SENDABLE_CHANNEL_IDS = []  

COLOR_PRESETS = [
    ("Blau (standard)", "blurple"),
    ("Rot", "red"),
    ("Grün", "green"),
    ("Gelb", "gold"),
    ("Lila", "purple"),
    ("Orange", "orange"),
    ("Aqua", "teal"),
    ("Dunkelgrau", "dark_grey"),
    ("Fuchsia", "fuchsia"),
    ("Dunkelblau", "dark_blue"),
    ("Dunkelgrün", "dark_green"),
    ("Dunkelrot", "dark_red"),
    ("Grau", "grey"),
]

def to_discord_color(value: str) -> discord.Color:
    v = value.strip().lower()
    if v.startswith("#") and len(v) == 7:
        try:
            return discord.Color(int(v[1:], 16))
        except Exception:
            pass
    mapping = {
        "blurple": discord.Color.blurple(),
        "red": discord.Color.red(),
        "green": discord.Color.green(),
        "gold": discord.Color.gold(),
        "purple": discord.Color.purple(),
        "orange": discord.Color.orange(),
        "teal": discord.Color.teal(),
        "dark_grey": discord.Color.dark_grey(),
        "fuchsia": discord.Color.fuchsia(),
        "dark_blue": discord.Color.dark_blue(),
        "dark_green": discord.Color.dark_green(),
        "dark_red": discord.Color.dark_red(),
        "grey": discord.Color.greyple(),
    }
    return mapping.get(v, discord.Color.blurple())


class EmbedModal(Modal, title="Embed erstellen"):
    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__()
        self.bot = bot
        self.guild = guild

        self.title_input = TextInput(label="Titel", required=True, max_length=256)
        self.description_input = TextInput(label="Beschreibung", style=discord.TextStyle.paragraph, required=True)
        self.image_input = TextInput(label="Bild-URL (oben/Thumbnail, optional)", required=False, max_length=500)
        self.image_bottom_input = TextInput(label="Bild-URL (unten im Embed, optional)", required=False, max_length=500)
        self.color_hex_input = TextInput(label="Farbe (optional, Hex wie #5865F2)", required=False, max_length=7, placeholder="#5865F2")

        self.add_item(self.title_input)
        self.add_item(self.description_input)
        self.add_item(self.image_input)
        self.add_item(self.image_bottom_input)
        self.add_item(self.color_hex_input)

    async def on_submit(self, interaction: Interaction):
        try:
            embed = discord.Embed(
                title=self.title_input.value,
                description=self.description_input.value,
                color=discord.Color.blurple()
            )
            if self.image_input.value.strip():
                embed.set_thumbnail(url=self.image_input.value.strip())
            if self.image_bottom_input.value.strip():
                embed.set_image(url=self.image_bottom_input.value.strip())
            if self.color_hex_input.value.strip():
                embed.color = to_discord_color(self.color_hex_input.value.strip())

            await interaction.response.send_message(
                "✅ Wähle **Farbe** und **Zielkanal**:",
                view=ChannelAndColorView(embed, self.guild),
                ephemeral=True
            )
        except Exception as e:
            traceback.print_exc()
            if not interaction.response.is_done():
                await interaction.response.send_message(f"❌ Fehler beim Erstellen der Auswahl: {e}", ephemeral=True)
            else:
                await interaction.followup.send(f"❌ Fehler beim Erstellen der Auswahl: {e}", ephemeral=True)


class ChannelAndColorView(View):
    def __init__(self, embed: discord.Embed, guild: discord.Guild):
        super().__init__(timeout=120)
        self.embed = embed
        self.guild = guild
        self.selected_color: discord.Color | None = None
        self.add_item(ColorSelect(self))
        self.add_item(ChannelSelect(self))


class ColorSelect(Select):
    def __init__(self, ctx: "ChannelAndColorView"):
        self.ctx = ctx
        options = [discord.SelectOption(label=name, value=val) for name, val in COLOR_PRESETS]
        options.insert(0, discord.SelectOption(label="(beibehalten)", value="keep"))
        super().__init__(placeholder="Farbe auswählen …", min_values=1, max_values=1, options=options, row=0, custom_id="embed_color_select")

    async def callback(self, interaction: Interaction):
        try:
            choice = self.values[0]
            if choice != "keep":
                self.ctx.selected_color = to_discord_color(choice)
            if self.ctx.selected_color:
                self.ctx.embed.color = self.ctx.selected_color
            await interaction.response.defer()
        except Exception:
            traceback.print_exc()
            if not interaction.response.is_done():
                await interaction.response.send_message("❌ Fehler beim Setzen der Farbe.", ephemeral=True)
            else:
                await interaction.followup.send("❌ Fehler beim Setzen der Farbe.", ephemeral=True)


class ChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, ctx: "ChannelAndColorView"):
        self.ctx = ctx
        super().__init__(
            placeholder="Zielkanal auswählen …",
            min_values=1,
            max_values=1,
            channel_types=[discord.ChannelType.text],
            row=1,
            custom_id="embed_target_channel"
        )

    async def callback(self, interaction: Interaction):
        try:
            ac = self.values[0]
            channel = interaction.guild.get_channel(ac.id) or await interaction.client.fetch_channel(ac.id)

            if SENDABLE_CHANNEL_IDS and channel.id not in SENDABLE_CHANNEL_IDS:
                await interaction.response.send_message("❌ Dieser Channel ist nicht erlaubt.", ephemeral=True)
                return

            if self.ctx.selected_color:
                self.ctx.embed.color = self.ctx.selected_color

            me = interaction.guild.me
            perms = channel.permissions_for(me)
            if not perms.send_messages:
                raise discord.Forbidden(channel, "Missing permission: Send Messages")
            if not perms.embed_links:
                raise discord.Forbidden(channel, "Missing permission: Embed Links")

            await channel.send(embed=self.ctx.embed)
            await interaction.response.edit_message(
                content=f"✅ Embed erfolgreich an {channel.mention} gesendet.",
                view=None
            )

        except Exception as e:
            traceback.print_exc()
            if not interaction.response.is_done():
                await interaction.response.send_message(f"❌ Fehler: {e}", ephemeral=True)
            else:
                await interaction.followup.send(f"❌ Fehler: {e}", ephemeral=True)


def panel_embed() -> discord.Embed:
    return discord.Embed(
        title="📣 Embed-Tool",
        description="Klicke unten auf **„Embed erstellen“**, um ein neues Embed zu erstellen.",
        color=discord.Color.blurple()
    )

class EmbedPanelView(View):
    def __init__(self, bot: commands.Bot):
        super().__init__(timeout=None)
        self.add_item(EmbedCreateButton(bot))

class EmbedCreateButton(Button):
    def __init__(self, bot: commands.Bot):
        super().__init__(label="📨 Embed erstellen", style=discord.ButtonStyle.primary, custom_id="embed_create_btn")
        self.bot = bot

    async def callback(self, interaction: Interaction):
        await interaction.response.send_modal(EmbedModal(self.bot, interaction.guild))


class EmbedSender(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="embedpanel", description="(Re)postet das Panel in den konfigurierten Channel")
    @app_commands.checks.has_permissions(administrator=True)
    async def embedpanel(self, interaction: Interaction):
        msg = await ensure_panel_message(self.bot)
        await interaction.response.send_message(f"✅ Panel aktiv in {msg.channel.mention}.", ephemeral=True)

async def ensure_panel_message(bot: commands.Bot) -> discord.Message:
    """Sichert, dass die Panel-Embed-Nachricht im Zielkanal existiert.
    Falls vorhanden: aktualisieren & View re-anhängen. Falls nicht: neu senden.
    """
    channel = bot.get_channel(PANEL_CHANNEL_ID) or await bot.fetch_channel(PANEL_CHANNEL_ID)
    view = EmbedPanelView(bot)  

    msg_id = None
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                msg_id = int(data.get("message_id", 0) or 0)
        except Exception:
            pass

    message = None
    if msg_id:
        try:
            message = await channel.fetch_message(msg_id)
            await message.edit(embed=panel_embed(), view=view)
        except Exception:
            message = None  
    if message is None:
        message = await channel.send(embed=panel_embed(), view=view)
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"message_id": message.id}, f)
        except Exception:
            traceback.print_exc()

    return message


async def setup(bot: commands.Bot):
    bot.add_view(EmbedPanelView(bot))
    bot.ensure_panel_message = ensure_panel_message  
    await bot.add_cog(EmbedSender(bot))
