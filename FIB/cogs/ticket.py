import discord
from discord.ext import commands
from discord import app_commands, Interaction
from discord.ui import View, Select, Button
import io
import json
import os
from dotenv import load_dotenv

# ---------- .env / Admin-Rollen ----------
load_dotenv()
def _parse_ids(raw: str) -> list[int]:
    if not raw:
        return []
    out = []
    for token in str(raw).replace(" ", "").split(","):
        if token.isdigit():
            out.append(int(token))
    return out

ADMIN_ROLE_IDS = _parse_ids(os.getenv("ADMIN_ROLE_IDS"))

# ---------- IDs / Konfiguration ----------
TICKET_PANEL_CHANNEL_ID = 1111111111111111111
OPEN_TICKET_CATEGORY_ID = 1111111111111111111
SUPPORT_ROLES = [1111111111111111111, 1111111111111111111]
ARCHIVE_CATEGORY_ID = 1111111111111111111

MOVE_CATEGORIES = {
    "bewerbung": 111111111111111111,   # <— ERSETZEN
    "sonstiges": 222222222222222222,   # <— ERSETZEN
}
PANEL_FILE = "database/ticket_panel.json"

CATEGORY_EMBEDS = {
    "bewerbung": {
        "title": "📝 Bewerbung",
        "description": (
            "Willkommen im Bewerbungsbereich!\n"
            "Bitte stelle dich kurz vor und beschreibe, wofür du dich bewirbst."
        ),
        "color": discord.Color.green(),
        # "thumbnail": "https://…"
    },
    "sonstiges": {
        "title": "📌 Sonstiges",
        "description": (
            "Willkommen!\n"
            "Bitte schildere dein Anliegen so genau wie möglich."
        ),
        "color": discord.Color.blurple(),
        # "thumbnail": "https://…"
    }
}

# ---------- Helper ----------
def is_admin(interaction: Interaction) -> bool:
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    member_role_ids = {r.id for r in member.roles}
    return any(rid in member_role_ids for rid in ADMIN_ROLE_IDS)

# ---------- Views / Components ----------
class TicketDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Bewerbung", value="bewerbung", emoji="📝"),
            discord.SelectOption(label="Sonstiges", value="sonstiges", emoji="📌"),
        ]
        super().__init__(
            placeholder="Kategorie auswählen...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_dropdown"
        )

    async def callback(self, interaction: Interaction):
        guild = interaction.guild
        category = guild.get_channel(OPEN_TICKET_CATEGORY_ID)
        cat_key = self.values[0].lower()

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        for rid in SUPPORT_ROLES:
            role = guild.get_role(rid)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

        ticket_channel = await guild.create_text_channel(
            name=f"{cat_key}-{interaction.user.name}",
            overwrites=overwrites,
            category=category
        )

        embed_conf = CATEGORY_EMBEDS.get(cat_key)
        if embed_conf:
            embed = discord.Embed(
                title=embed_conf["title"],
                description=embed_conf["description"],
                color=embed_conf["color"]
            )
            thumb = embed_conf.get("thumbnail")
            if thumb:
                embed.set_thumbnail(url=thumb)
            await ticket_channel.send(f"{interaction.user.mention}", embed=embed, view=TicketControlView())
        else:
            await ticket_channel.send(f"{interaction.user.mention}, dein Ticket wurde erstellt!")

        await interaction.response.send_message(f"✅ Ticket erstellt: {ticket_channel.mention}", ephemeral=True)
        try:
            await interaction.message.edit(view=TicketView())
        except Exception as e:
            print(f"⚠️ Dropdown zurücksetzen fehlgeschlagen: {e}")

class TicketView(View):
    def __init__(self):
        super().__init__(timeout=None)  # persistent
        self.add_item(TicketDropdown())

class TicketControlView(View):
    def __init__(self):
        super().__init__(timeout=None)  # persistent

    @discord.ui.button(label="🔒 Ticket schließen", style=discord.ButtonStyle.danger, custom_id="ticket_close")
    async def close_ticket(self, interaction: Interaction, button: Button):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await send_transcript(interaction)
        category = interaction.guild.get_channel(ARCHIVE_CATEGORY_ID)
        await interaction.channel.edit(category=category)
        await interaction.channel.send("✅ Ticket wurde geschlossen und archiviert.")

    @discord.ui.button(label="🗑️ Ticket löschen", style=discord.ButtonStyle.secondary, custom_id="ticket_delete")
    async def delete_ticket(self, interaction: Interaction, button: Button):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        confirm_view = ConfirmDeleteView()
        await interaction.response.send_message("⚠️ Ticket löschen bestätigen:", view=confirm_view, ephemeral=True)

class ConfirmDeleteView(View):
    def __init__(self):
        super().__init__(timeout=None)  # <-- persistente View!

    @discord.ui.button(label="✅ Ja, löschen", style=discord.ButtonStyle.danger, custom_id="ticket_delete_confirm")
    async def confirm_delete(self, interaction: Interaction, button: Button):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await send_transcript(interaction)
        await interaction.response.send_message("🗑️ Ticket wird gelöscht...", ephemeral=True)
        await interaction.channel.delete()

    @discord.ui.button(label="❌ Abbrechen", style=discord.ButtonStyle.secondary, custom_id="ticket_delete_cancel")
    async def cancel_delete(self, interaction: Interaction, button: Button):
        await interaction.response.send_message("❌ Ticket löschen abgebrochen.", ephemeral=True)

class MoveDropdown(Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Bewerbung", value="bewerbung"),
            discord.SelectOption(label="Sonstiges", value="sonstiges"),
        ]
        super().__init__(
            placeholder="Wähle eine Kategorie für das Ticket...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="move_dropdown"
        )

    async def callback(self, interaction: Interaction):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        ziel = self.values[0]
        category = interaction.guild.get_channel(MOVE_CATEGORIES[ziel])
        await interaction.channel.edit(category=category)
        await interaction.channel.send(f"📌 Ticket verschoben nach **{ziel.capitalize()}**.")
        await interaction.response.send_message(f"✅ Ticket verschoben nach {ziel.capitalize()}.", ephemeral=True)

class MoveView(View):
    def __init__(self):
        super().__init__(timeout=None)  # <-- persistente View!
        self.add_item(MoveDropdown())

# ---------- Transcript ----------
async def send_transcript(interaction: Interaction):
    messages = [m async for m in interaction.channel.history(limit=None, oldest_first=True)]
    lines = []

    for m in messages:
        content = m.content or ""
        for user in m.mentions:
            content = content.replace(f"<@{user.id}>", f"@{user.display_name}")
        attachments = "".join(f"\n[Attachment: {a.url}]" for a in m.attachments)
        lines.append(f"[{m.created_at.strftime('%d.%m.%Y %H:%M')}] {m.author}: {content}{attachments}")

    transcript = "\n".join(lines) or "(leer)"
    file = discord.File(io.BytesIO(transcript.encode("utf-8")), filename="transcript.txt")

    try:
        await interaction.user.send("Hier ist dein Transcript:", file=file)
    except Exception:
        await interaction.channel.send("⚠️ Transcript konnte nicht per DM gesendet werden.", file=file)

# ---------- Cog ----------
class TicketCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._views_registered = False

    def _register_persistent_views(self):
        if self._views_registered:
            return
        self.bot.add_view(TicketView())
        self.bot.add_view(TicketControlView())
        self.bot.add_view(ConfirmDeleteView())
        self.bot.add_view(MoveView())
        self._views_registered = True
        print("✅ Persistente Views registriert.")

    @commands.Cog.listener()
    async def on_ready(self):
        await self.bot.wait_until_ready()
        self._register_persistent_views()

        channel = self.bot.get_channel(TICKET_PANEL_CHANNEL_ID)
        if not channel:
            print("⚠️ Ticket-Panel-Kanal nicht gefunden.")
            return

        # vorhandenes Panel beibehalten
        if os.path.exists(PANEL_FILE):
            try:
                with open(PANEL_FILE, "r") as f:
                    data = json.load(f)
                message_id = data.get("message_id")
            except Exception:
                message_id = None

            if message_id:
                try:
                    await channel.fetch_message(message_id)
                    print("✅ Panel gefunden, Views neu registriert.")
                    return
                except discord.NotFound:
                    print("ℹ️ Panel-Message existiert nicht mehr – erstelle neu.")
                except Exception as e:
                    print(f"⚠️ Panel-Check fehlgeschlagen: {e}")

        # neues Panel erstellen
        embed = discord.Embed(
            title="🎫 Support",
            description="**DE** Bitte wähle eine Kategorie aus, um ein Ticket zu eröffnen.\n**EN** Please choose a category.",
            color=discord.Color.blurple()
        )
        # embed.set_thumbnail(url="https://…")
        msg = await channel.send(embed=embed, view=TicketView())

        os.makedirs(os.path.dirname(PANEL_FILE), exist_ok=True)
        with open(PANEL_FILE, "w") as f:
            json.dump({"message_id": msg.id}, f)

        print("✅ Neues Ticket-Panel erstellt.")

    # ----- Slash-Commands (Admin-Rollen erforderlich) -----
    @app_commands.command(name="tadd", description="Fügt jemanden zum Ticket hinzu")
    async def tadd(self, interaction: Interaction, user: discord.Member):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await interaction.channel.set_permissions(user, view_channel=True, send_messages=True)
        await interaction.response.send_message(f"✅ {user.mention} wurde hinzugefügt.", ephemeral=True)

    @app_commands.command(name="tremove", description="Entfernt jemanden aus dem Ticket")
    async def tremove(self, interaction: Interaction, user: discord.Member):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await interaction.channel.set_permissions(user, overwrite=None)
        await interaction.response.send_message(f"❌ {user.mention} wurde entfernt.", ephemeral=True)

    @app_commands.command(name="trename", description="Ticket umbenennen")
    async def trename(self, interaction: Interaction, neuer_name: str):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await interaction.channel.edit(name=neuer_name)
        await interaction.response.send_message(f"✏️ Ticket umbenannt zu `{neuer_name}`.", ephemeral=True)

    @app_commands.command(name="tmove", description="Ticket in eine andere Kategorie verschieben")
    async def tmove(self, interaction: Interaction):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await interaction.response.send_message("➡️ Bitte wähle eine Kategorie:", view=MoveView(), ephemeral=True)

    @app_commands.command(name="tclose", description="Ticket schließen und Transcript senden")
    async def tclose(self, interaction: Interaction):
        if not is_admin(interaction):
            return await interaction.response.send_message("⛔ Du hast keine Berechtigung.", ephemeral=True)
        await TicketControlView().close_ticket(interaction, None)

async def setup(bot):
    await bot.add_cog(TicketCog(bot))
