import os
import sqlite3
import datetime
import asyncio
import discord
from discord.ext import commands

DB_PATH = "sanktionen.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS sanctions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        author_id INTEGER NOT NULL,
        reason TEXT NOT NULL,
        penalty TEXT NOT NULL,
        paid INTEGER DEFAULT 0,
        log_channel_id INTEGER,
        log_message_id INTEGER,
        created_at TEXT NOT NULL
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """)
    conn.commit()
    conn.close()

def insert_sanction(user_id, author_id, reason, penalty, log_channel_id, log_message_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    now = datetime.datetime.utcnow().isoformat()
    cur.execute("""
    INSERT INTO sanctions (user_id, author_id, reason, penalty, paid, log_channel_id, log_message_id, created_at)
    VALUES (?, ?, ?, ?, 0, ?, ?, ?)
    """, (user_id, author_id, reason, penalty, log_channel_id, log_message_id, now))
    conn.commit()
    sid = cur.lastrowid
    conn.close()
    return sid

def mark_paid(sid):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("UPDATE sanctions SET paid = 1 WHERE id = ?", (sid,))
    conn.commit()
    ok = cur.rowcount > 0
    conn.close()
    return ok

def get_sanction(sid):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""SELECT
        id, user_id, author_id, reason, penalty, paid, log_channel_id, log_message_id, created_at
        FROM sanctions WHERE id = ?""", (sid,))
    row = cur.fetchone()
    conn.close()
    return row

def get_setting(key):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
    res = cur.fetchone()
    conn.close()
    return res[0] if res else None

def set_setting(key, value):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
    conn.commit()
    conn.close()

def make_panel_embed():
    e = discord.Embed(
        title="Sanktions-Panel",
        description=(
            "• **Sanktion ausstellen** → User wählen → Grund & Strafe eintippen → bestätigen\n"
            "• **Sanktion bezahlt** → Sanktions-ID eingeben → bezahlt setzen"
        ),
        color=discord.Color.blurple()
    )
    return e

def make_embed_for_sanction(sid, user, author, reason, penalty, paid):
    color = discord.Color.green() if paid else discord.Color.red()
    e = discord.Embed(title=f"Sanktion #{sid}", color=color, timestamp=datetime.datetime.utcnow())
    e.add_field(name="Ziel-User", value=f"{user.mention if hasattr(user, 'mention') else user}", inline=False)
    e.add_field(name="Grund", value=reason or "-", inline=True)
    e.add_field(name="Strafe", value=penalty or "-", inline=True)
    e.add_field(name="Status", value="Bezahlt" if paid else "Offen", inline=False)
    e.set_footer(text=f"Verhaengt von {author} | ID: {sid}")
    return e

class SanctionModal(discord.ui.Modal, title="Neue Sanktion erstellen"):
    grund = discord.ui.TextInput(label="Grund", required=True, max_length=400)
    strafe = discord.ui.TextInput(label="Strafe", required=True, max_length=200)

    def __init__(self, user_id: int):
        super().__init__(custom_id=f"modal_sanction_{user_id}")
        self.user_id = user_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            cog: "Sanktion" = interaction.client.get_cog("Sanktion")  # type: ignore
            if not cog:
                await interaction.followup.send("Interner Fehler: Cog nicht geladen.", ephemeral=True)
                return

            log_channel = await cog.fetch_channel_safe(cog.log_channel_id)
            if not log_channel:
                await interaction.followup.send("Log-Channel nicht gefunden oder keine Rechte.", ephemeral=True)
                return

            guild = interaction.guild
            user_obj = guild.get_member(self.user_id) if guild else None
            if user_obj is None:
                user_obj = await interaction.client.fetch_user(self.user_id)

            temp = discord.Embed(
                title="Sanktion wird erstellt...",
                description=f"User: {user_obj.mention}\nGrund: {self.grund}\nStrafe: {self.strafe}",
                color=discord.Color.red()
            )
            sent = await log_channel.send(embed=temp)

            sid = insert_sanction(user_obj.id, interaction.user.id, str(self.grund), str(self.strafe), log_channel.id, sent.id)
            final = make_embed_for_sanction(sid, user_obj, interaction.user, str(self.grund), str(self.strafe), paid=False)
            await sent.edit(embed=final)

            await interaction.followup.send(f"Sanktion erstellt (ID {sid}).", ephemeral=True)
        except Exception as e:
            print(f"[SanctionModal] Fehler: {e}")
            try:
                await interaction.followup.send(f"Fehler: {e}", ephemeral=True)
            except Exception:
                pass

class SanctionStartView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.user_select = discord.ui.UserSelect(
            custom_id="start_user_select",
            placeholder="Ziel-User waehlen",
            min_values=1, max_values=1
        )
        self.add_item(self.user_select)

    @discord.ui.button(label="Weiter", style=discord.ButtonStyle.primary, custom_id="start_next_btn")
    async def weiter(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            if not self.user_select.values:
                await interaction.response.send_message("Bitte zuerst einen Benutzer waehlen.", ephemeral=True)
                return
            target = self.user_select.values[0]
            await interaction.response.send_modal(SanctionModal(user_id=target.id))
        except Exception as e:
            print(f"[WeiterButton] Fehler: {e}")
            try:
                await interaction.response.send_message(f"Fehler: {e}", ephemeral=True)
            except Exception:
                pass

class PaidModal(discord.ui.Modal, title="Sanktion bezahlt setzen"):
    sanction_id = discord.ui.TextInput(label="Sanktions-ID", required=True, max_length=12)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            cog: "Sanktion" = interaction.client.get_cog("Sanktion")  # type: ignore
            if not cog:
                await interaction.followup.send("Interner Fehler: Cog nicht geladen.", ephemeral=True)
                return

            if isinstance(interaction.user, discord.Member):
                if not any(r.id in cog.admin_role_ids for r in interaction.user.roles):
                    await interaction.followup.send("Keine Berechtigung.", ephemeral=True)
                    return

            try:
                sid = int(str(self.sanction_id))
            except ValueError:
                await interaction.followup.send("Ungueltige ID.", ephemeral=True)
                return

            row = get_sanction(sid)
            if not row:
                await interaction.followup.send("Keine Sanktion mit dieser ID gefunden.", ephemeral=True)
                return

            _, user_id, author_id, reason, penalty, paid, log_channel_id, msg_id, _ = row
            if paid:
                await interaction.followup.send("Diese Sanktion ist bereits bezahlt.", ephemeral=True)
                return

            if not mark_paid(sid):
                await interaction.followup.send("DB-Fehler beim Setzen auf bezahlt.", ephemeral=True)
                return

            ch = await cog.fetch_channel_safe(log_channel_id)
            if ch is None:
                print(f"[PaidModal] Log-Channel {log_channel_id} nicht erreichbar. DB gesetzt.")
                await interaction.followup.send("Bezahlt gesetzt. Embed konnte nicht aktualisiert werden (Log-Channel).", ephemeral=True)
                return

            try:
                msg = await ch.fetch_message(msg_id)
            except Exception as e:
                print(f"[PaidModal] Log-Message {msg_id} nicht erreichbar: {e}")
                await interaction.followup.send("Bezahlt gesetzt. Embed-Nachricht nicht gefunden.", ephemeral=True)
                return

            guild = interaction.guild
            user = guild.get_member(user_id) if guild else None
            if user is None:
                user = await interaction.client.fetch_user(user_id)
            author = guild.get_member(author_id) if guild else None
            if author is None:
                author = await interaction.client.fetch_user(author_id)

            updated = make_embed_for_sanction(sid, user, author, reason, penalty, True)
            await msg.edit(embed=updated)

            await interaction.followup.send(f"Sanktion {sid} als bezahlt markiert.", ephemeral=True)
        except Exception as e:
            print(f"[PaidModal] Fehler: {e}")
            try:
                await interaction.followup.send(f"Fehler: {e}", ephemeral=True)
            except Exception:
                pass

class PanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Sanktion ausstellen", style=discord.ButtonStyle.danger, custom_id="panel_issue")
    async def sanktion_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Formular oeffnen...", view=SanctionStartView(), ephemeral=True)

    @discord.ui.button(label="Sanktion bezahlt", style=discord.ButtonStyle.success, custom_id="panel_paid")
    async def bezahlt_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PaidModal())

class Sanktion(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_db()

        self.panel_channel_id = int(os.getenv("SANCTION_PANEL_CHANNEL_ID", "0"))
        self.log_channel_id   = int(os.getenv("SANCTION_LOG_CHANNEL_ID", "0"))
        admin_raw = (os.getenv("ADMIN_ROLE_IDS") or "").strip()
        self.admin_role_ids = [int(x.strip()) for x in admin_raw.split(",") if x.strip().isdigit()]

        self.bot.add_view(PanelView())
        self.bot.loop.create_task(self.ensure_panel())

    async def fetch_channel_safe(self, channel_id: int):
        """TextChannel oder Thread holen; None wenn nicht erreichbar/keine Rechte."""
        ch = self.bot.get_channel(channel_id)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(channel_id)
            except Exception as e:
                print(f"[fetch_channel_safe] Fehler fuer {channel_id}: {e}")
                return None
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            return ch
        print(f"[fetch_channel_safe] Channel {channel_id} ist kein TextChannel/Thread: {type(ch)}")
        return None

    async def ensure_panel(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(1.0)
        try:
            ch = await self.fetch_channel_safe(self.panel_channel_id)
            if ch is None:
                print("[Panel] Channel nicht gefunden oder keine Rechte.")
                return

            msg_id = get_setting("sanction_panel_msg_id")
            msg = None
            if msg_id:
                try:
                    msg = await ch.fetch_message(int(msg_id))
                except Exception:
                    msg = None

            embed = make_panel_embed()
            view = PanelView()
            if msg is None:
                sent = await ch.send(embed=embed, view=view)
                set_setting("sanction_panel_msg_id", sent.id)
                print("[Panel] Sanktions-Panel erstellt.")
            else:
                await msg.edit(embed=embed, view=view)
                print("[Panel] Sanktions-Panel aktualisiert.")
        except Exception as e:
            print(f"[ensure_panel] Fehler: {e}")

async def setup(bot: commands.Bot):
    await bot.add_cog(Sanktion(bot))
