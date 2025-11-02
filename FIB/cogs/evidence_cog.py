from __future__ import annotations
import datetime as dt
import logging
import sqlite3
import traceback
import io
import json
from typing import List, Optional, Dict, Tuple, Set

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("evidence_cog")
if not log.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(name)s: %(message)s"
    )

DB_PATH = "evidence.db"

ALLOWED_EVIDENCE_CHANNEL_IDS: set[int] = {1111111111111111111}  
ALLOWED_ROLE_IDS: set[int] = {1111111111111111111, 1111111111111111111}

DELETE_SOURCE_MESSAGE_AFTER_POST: bool = True

_PROMPT_BY_ORIGINAL: Dict[int, int] = {}

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS crimes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    message_id INTEGER,
    source_channel_id INTEGER,
    target_channel_id INTEGER,
    image_url TEXT NOT NULL,
    image_urls TEXT,
    description TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS evidence_crimes (
    evidence_id INTEGER NOT NULL,
    crime_id INTEGER NOT NULL,
    PRIMARY KEY (evidence_id, crime_id),
    FOREIGN KEY (evidence_id) REFERENCES evidence(id) ON DELETE CASCADE,
    FOREIGN KEY (crime_id) REFERENCES crimes(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS evidence_involved (
    evidence_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('author','involved')),
    PRIMARY KEY (evidence_id, user_id),
    FOREIGN KEY (evidence_id) REFERENCES evidence(id) ON DELETE CASCADE
);
"""

async def init_db():
    conn = get_conn()
    try:
        conn.executescript(SCHEMA_SQL)
        try:
            cur = conn.execute("PRAGMA table_info(evidence)")
            cols = {r["name"] for r in cur.fetchall()}
            if "image_urls" not in cols:
                conn.execute("ALTER TABLE evidence ADD COLUMN image_urls TEXT")
        except Exception:
            pass
        conn.commit()
    finally:
        conn.close()

async def replace_crimes(names: List[str]):
    """Ersetzt den kompletten crimes-Bestand (löscht alte Einträge)."""
    conn = get_conn()
    try:
        with conn:
            conn.execute("DELETE FROM crimes")
            if names:
                conn.executemany(
                    "INSERT INTO crimes(name) VALUES (?)",
                    [(n.strip(),) for n in names if n.strip()],
                )
    finally:
        conn.close()

def fetch_crimes() -> List[sqlite3.Row]:
    conn = get_conn()
    try:
        cur = conn.execute("SELECT id, name FROM crimes ORDER BY name ASC")
        return cur.fetchall()
    finally:
        conn.close()

def insert_evidence(
    guild_id: int,
    author_id: int,
    message_id: int | None,
    source_channel_id: int,
    target_channel_id: int,
    image_urls: List[str],
    description: str,
    crime_ids: List[int],
    involved_ids: List[int],
) -> int:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO evidence (guild_id, author_id, message_id, source_channel_id, target_channel_id, image_url, image_urls, description)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                guild_id,
                author_id,
                message_id,
                source_channel_id,
                target_channel_id,
                image_urls[0] if image_urls else "",
                json.dumps(image_urls, ensure_ascii=False),
                description,
            ),
        )
        evidence_id = cur.lastrowid
        cur.executemany(
            "INSERT OR IGNORE INTO evidence_crimes (evidence_id, crime_id) VALUES (?,?)",
            [(evidence_id, cid) for cid in crime_ids],
        )
        cur.execute(
            "INSERT OR IGNORE INTO evidence_involved (evidence_id, user_id, role) VALUES (?,?,'author')",
            (evidence_id, author_id),
        )
        for uid in involved_ids:
            if uid != author_id:
                cur.execute(
                    "INSERT OR IGNORE INTO evidence_involved (evidence_id, user_id, role) VALUES (?,?,'involved')",
                    (evidence_id, uid),
                )
        conn.commit()
        return evidence_id
    finally:
        conn.close()

def points_last_7_days(guild_id: int, user_id: int) -> tuple[float, int, int]:
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            SELECT SUM(CASE WHEN role='author' THEN 1.0 ELSE 0.5 END) AS pts,
                   SUM(CASE WHEN role='author' THEN 1 ELSE 0 END) AS authored,
                   SUM(CASE WHEN role='involved' THEN 1 ELSE 0 END) AS involved
            FROM evidence_involved ei
            JOIN evidence e ON e.id = ei.evidence_id
            WHERE e.guild_id = ?
              AND ei.user_id = ?
              AND e.created_at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 days')
            """,
            (guild_id, user_id),
        )
        row = cur.fetchone()
        if not row or row[0] is None:
            return (0.0, 0, 0)
        return (float(row[0]), int(row[1] or 0), int(row[2] or 0))
    finally:
        conn.close()

def is_user_allowed(member: discord.Member) -> bool:
    if not ALLOWED_ROLE_IDS:
        return True
    own = {r.id for r in member.roles}
    return bool(own & ALLOWED_ROLE_IDS)

def short_tb() -> str:
    tb = traceback.format_exc().strip().splitlines()
    return tb[-1] if tb else "unbekannt"

async def resolve_text_channel(raw_channel: discord.abc.Snowflake, interaction: discord.Interaction) -> Optional[discord.TextChannel]:
    """Macht aus einem AppCommandChannel/Proxy einen echten TextChannel."""
    if isinstance(raw_channel, discord.TextChannel):
        return raw_channel

    ch_id = getattr(raw_channel, "id", None)
    if ch_id is None:
        return None

    ch = interaction.guild.get_channel(ch_id) if interaction.guild else None
    if ch is None:
        ch = interaction.client.get_channel(ch_id)
    if ch is None:
        try:
            ch = await interaction.client.fetch_channel(ch_id)
        except Exception:
            ch = None

    return ch if isinstance(ch, discord.TextChannel) else None

def build_copy_text(
    guild: Optional[discord.Guild],
    target_channel: discord.TextChannel,
    author: discord.Member,
    description: str,
    crime_names: List[str],
    involved_ids: List[int],
    original_url: str,
    image_urls: List[str],
    created_at: dt.datetime,
) -> str:
    gname = guild.name if guild else "Unbekannter Server"
    inv_mentions = ", ".join(f"@{author.guild.get_member(uid).display_name if author.guild and author.guild.get_member(uid) else uid}" for uid in involved_ids)
    crimes_line = ", ".join(crime_names) if crime_names else "-"
    time_date = created_at.strftime("%d.%m.%Y")
    time_time = created_at.strftime("%H:%M")
    img_block = "\n".join(image_urls) if image_urls else "-"
    lines = [
        f"Datum: {time_date}",
        f"Uhrzeit: {time_time}",
        f"Beteiligte Einheiten: {inv_mentions or '-'}",
        f"Sachverhalt: {description or '-'}",
        f"Gebrochene Gesetze: {crimes_line}",
        f"Beweise:\n{img_block}",
        f"Original: {original_url}",
        f"Familie/Channel: #{target_channel.name}",
        f"Server: {gname}",
    ]
    return "\n".join(lines)

class BeweisModal(discord.ui.Modal, title="Beweis erfassen – Kurzbeschreibung"):
    beschreibung = discord.ui.TextInput(
        label="Kurzer Sachverhalt",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=True,
        placeholder="Was ist passiert?",
    )

    def __init__(self, message: discord.Message, author: discord.Member):
        super().__init__()
        self.message = message
        self.author = author

    async def on_submit(self, interaction: discord.Interaction):
        if not is_user_allowed(interaction.user):
            return await interaction.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)

        try:
            crimes = fetch_crimes()
        except Exception:
            log.exception("fetch_crimes failed")
            return await interaction.response.send_message(
                f"❌ DB-Fehler: fetch_crimes → {short_tb()}", ephemeral=True
            )
        if not crimes:
            return await interaction.response.send_message(
                "❌ Keine Straftaten in der DB. Bitte Bot neu starten (Seeding).", ephemeral=True
            )

        try:
            view = AuswahlView(author=self.author, crimes=crimes)
            await interaction.response.send_message(
                "Bitte Angaben vervollständigen und speichern:", view=view, ephemeral=True
            )
        except Exception:
            log.exception("send view failed")
            return

        await view.wait()
        if not view.saved:
            return

        try:
            target_channel = view.selected_channel()
            if not target_channel:
                return await interaction.followup.send("⚠️ Kein Ziel-Channel gewählt.", ephemeral=True)

            target_channel = await resolve_text_channel(target_channel, interaction)
            if target_channel is None:
                return await interaction.followup.send("⚠️ Konnte Ziel-Channel nicht auflösen.", ephemeral=True)

            images = [
                a for a in self.message.attachments
                if a.content_type and a.content_type.startswith("image/")
            ]
            if not images:
                return await interaction.followup.send("⚠️ Kein Bild in der Originalnachricht.", ephemeral=True)

            crime_ids = view.selected_crime_ids()
            if not crime_ids:
                return await interaction.followup.send("⚠️ Bitte mindestens eine Straftat wählen.", ephemeral=True)

            involved_ids = view.selected_user_ids()
            description = str(self.beschreibung.value).strip()
        except Exception:
            log.exception("validate selection failed")
            return await interaction.followup.send(f"❌ Fehler bei der Auswahl: {short_tb()}", ephemeral=True)

        image_urls = [a.url for a in images]
        try:
            eid = insert_evidence(
                guild_id=interaction.guild_id,
                author_id=self.author.id,
                message_id=self.message.id,
                source_channel_id=self.message.channel.id,
                target_channel_id=target_channel.id,
                image_urls=image_urls,
                description=description,
                crime_ids=crime_ids,
                involved_ids=involved_ids,
            )
        except Exception:
            log.exception("insert_evidence failed")
            return await interaction.followup.send(
                f"❌ DB-Fehler beim Speichern: {short_tb()}", ephemeral=True
            )

        try:
            id_to_name = {int(r["id"]): str(r["name"]) for r in crimes}
            crime_names = [id_to_name.get(c, str(c)) for c in crime_ids]

            now = dt.datetime.utcnow()
            date_str = now.strftime("%d.%m.%Y")
            time_str = now.strftime("%H:%M")

            involved_mentions = ", ".join(f"<@{i}>" for i in involved_ids) if involved_ids else "-"

            content_lines = [
                f"Datum: {date_str}",
                f"Uhrzeit: {time_str}",
                f"Beteiligte Einheiten: {involved_mentions}",
                f"Sachverhalt: {description or '-'}",
                f"Gebrochene Gesetze: {', '.join(crime_names) if crime_names else '-'}",
                "Beweise:",
            ]
            content = "\n".join(content_lines)

            files: List[discord.File] = []
            for a in images:
                try:
                    files.append(await a.to_file())
                except Exception:
                    log.exception("to_file failed for an attachment")

            await target_channel.send(
                content=content,
                files=files if files else None,
                allowed_mentions=discord.AllowedMentions.none()
            )

            if DELETE_SOURCE_MESSAGE_AFTER_POST:
                try:
                    await self.message.delete(reason="Beweis erfasst und im Zielkanal veröffentlicht")
                except Exception:
                    log.exception("Konnte Ursprungsnachricht nicht löschen – fehlen Rechte?")
                reply_id = _PROMPT_BY_ORIGINAL.pop(self.message.id, None)
                if reply_id:
                    try:
                        ch = self.message.channel
                        if isinstance(ch, (discord.TextChannel, discord.Thread)):
                            msg = await ch.fetch_message(reply_id)
                            await msg.delete(reason="Beweis erfasst – Button entfernt")
                    except Exception:
                        log.exception("Konnte Bot-Button-Reply nicht löschen")

            copy_text = build_copy_text(
                guild=interaction.guild,
                target_channel=target_channel,
                author=self.author,
                description=description,
                crime_names=crime_names,
                involved_ids=involved_ids,
                original_url=self.message.jump_url,
                image_urls=image_urls,
                created_at=now,
            )
            file_bytes = io.BytesIO(copy_text.encode("utf-8"))
            file = discord.File(file_bytes, filename=f"beweis_{eid}.txt")
            await interaction.followup.send(
                content=f"📄 **Kopiertext** (zum Einfügen in Word). Du kannst auch die angehängte Datei speichern:\n```txt\n{copy_text}\n```",
                ephemeral=True,
                file=file,
            )

        except Exception:
            log.exception("send plain text / files failed")
            return await interaction.followup.send(
                f"❌ Konnte Text oder Dateien nicht posten (Berechtigungen?): {short_tb()}",
                ephemeral=True,
            )

        await interaction.followup.send(
            f"✅ Beweis gespeichert (ID {eid}) und im {target_channel.mention} veröffentlicht.",
            ephemeral=True,
        )

class AuswahlView(discord.ui.View):
    def __init__(self, author: discord.Member, crimes: List[sqlite3.Row]):
        super().__init__(timeout=600)
        self.author = author
        self.saved = False

        self._all_crimes: List[Tuple[int, str]] = [(int(r["id"]), str(r["name"])) for r in crimes]
        self.filter_law: str = "ALLE"  
        self.page: int = 0             
        self._selected_ids: Set[int] = set()   

        self.channel_select = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text],
            placeholder="Familien-Channel wählen …",
            row=0
        )
        self.channel_select.callback = self._defer_ephemeral
        self.add_item(self.channel_select)

        self.user_select = discord.ui.UserSelect(
            placeholder="Beteiligte Einheiten (Autor automatisch dabei)",
            min_values=0,
            max_values=25,
            row=1
        )
        self.user_select.callback = self._defer_ephemeral
        self.add_item(self.user_select)

        self.law_select = discord.ui.Select(
            placeholder="Gesetz filtern … (optional)",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="Alle Gesetze", value="ALLE", emoji="📚", default=True),
                discord.SelectOption(label="BtMG", value="BtMG"),
                discord.SelectOption(label="StGB", value="StGB"),
                discord.SelectOption(label="StVO", value="StVO"),
                discord.SelectOption(label="WaffG", value="WaffG"),
                discord.SelectOption(label="TSG",  value="TSG"),
            ],
            row=2
        )
        self.law_select.callback = self._on_law_changed
        self.add_item(self.law_select)

        self.crime_select = discord.ui.Select(
            placeholder="Straftaten auswählen …",
            min_values=0,
            max_values=25,
            options=[],
            row=3
        )
        self.crime_select.callback = self._on_crime_changed  
        self.add_item(self.crime_select)

        self.add_item(self.PrevButton(self, row=4))
        self.add_item(self.NextButton(self, row=4))
        self.add_item(self.SaveButton(self, row=4))
        self.add_item(self.CancelButton(self, row=4))

        self._refresh_crime_options()

    class PrevButton(discord.ui.Button):
        def __init__(self, owner:"AuswahlView", row:int):
            super().__init__(style=discord.ButtonStyle.secondary, emoji="◀️", row=row)
            self.owner = owner
        async def callback(self, interaction: discord.Interaction):
            self.owner._commit_page_selection()
            if self.owner.page > 0:
                self.owner.page -= 1
            await self.owner._edit_view(interaction)

    class NextButton(discord.ui.Button):
        def __init__(self, owner:"AuswahlView", row:int):
            super().__init__(style=discord.ButtonStyle.secondary, emoji="▶️", row=row)
            self.owner = owner
        async def callback(self, interaction: discord.Interaction):
            self.owner._commit_page_selection()
            if (self.owner.page + 1) < self.owner._page_count():
                self.owner.page += 1
            await self.owner._edit_view(interaction)

    class SaveButton(discord.ui.Button):
        def __init__(self, owner:"AuswahlView", row:int):
            super().__init__(label="Speichern", style=discord.ButtonStyle.success, row=row)
            self.owner = owner
        async def callback(self, interaction: discord.Interaction):
            self.owner._commit_page_selection()
            if not self.owner.channel_select.values:
                await interaction.response.send_message("⚠️ Bitte einen Ziel-Channel wählen.", ephemeral=True)
                return
            if not self.owner.selected_crime_ids():
                await interaction.response.send_message("⚠️ Bitte mindestens eine Straftat wählen.", ephemeral=True)
                return
            self.owner.saved = True
            self.owner.stop()
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)

    class CancelButton(discord.ui.Button):
        def __init__(self, owner:"AuswahlView", row:int):
            super().__init__(label="Abbrechen", style=discord.ButtonStyle.secondary, row=row)
            self.owner = owner
        async def callback(self, interaction: discord.Interaction):
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
            self.owner.saved = False
            self.owner.stop()

    def _filtered(self) -> List[Tuple[int, str]]:
        if self.filter_law == "ALLE":
            return self._all_crimes
        prefix = f"{self.filter_law}:"
        return [(cid, name) for cid, name in self._all_crimes if name.startswith(prefix)]

    def _page_count(self) -> int:
        total = len(self._filtered())
        return max(1, (total + 25 - 1) // 25)

    def _values_to_ids(self, values: List[str]) -> List[int]:
        out: List[int] = []
        for v in values:
            if v != "-1":
                try:
                    out.append(int(v))
                except ValueError:
                    pass
        return out

    def _current_page_ids(self) -> Set[int]:
        ids: Set[int] = set()
        for opt in self.crime_select.options:
            if opt.value != "-1":
                try:
                    ids.add(int(opt.value))
                except ValueError:
                    pass
        return ids

    def _commit_page_selection(self):
        """Übernimmt die Auswahl der aktuellen Seite in self._selected_ids."""
        page_ids = self._current_page_ids()
        current_sel = set(self._values_to_ids(list(self.crime_select.values)))
        self._selected_ids = (self._selected_ids - page_ids) | current_sel

    def _refresh_crime_options(self):
        data = self._filtered()
        self.page = min(self.page, self._page_count() - 1)
        start = self.page * 25
        end = start + 25
        slice_items = data[start:end]

        page_opts = [
            discord.SelectOption(label=name, value=str(cid), default=(cid in self._selected_ids))
            for cid, name in slice_items
        ]
        if not page_opts:
            page_opts = [discord.SelectOption(label="(keine Einträge)", value="-1")]

        self.crime_select.options = page_opts
        self.crime_select.max_values = min(25, len([o for o in page_opts if o.value != "-1"]))

        total = len(data)
        shown_from = min(start + 1, total) if total else 0
        shown_to = min(end, total)
        sel_count = len(self._selected_ids)
        self.crime_select.placeholder = (
            f"Straftaten auswählen …  (Seite {self.page+1}/{self._page_count()} · "
            f"{shown_from}-{shown_to} von {total} · ausgewählt: {sel_count})"
        )

    async def _edit_view(self, interaction: discord.Interaction):
        self._refresh_crime_options()
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(view=self)
            else:
                await interaction.edit_original_response(view=self)
        except discord.InteractionResponded:
            try:
                await interaction.edit_original_response(view=self)
            except Exception:
                pass

    async def _on_law_changed(self, interaction: discord.Interaction):
        self._commit_page_selection()
        self.filter_law = self.law_select.values[0] if self.law_select.values else "ALLE"
        self.page = 0
        await self._edit_view(interaction)

    async def _on_crime_changed(self, interaction: discord.Interaction):
        self._commit_page_selection()
        await self._defer_ephemeral(interaction)

    async def _defer_ephemeral(self, interaction: discord.Interaction):
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True, thinking=False)
        except discord.InteractionResponded:
            pass

    def selected_channel(self) -> Optional[discord.TextChannel]:
        return self.channel_select.values[0] if self.channel_select.values else None

    def selected_user_ids(self) -> List[int]:
        ids = {self.author.id}
        for u in self.user_select.values:
            ids.add(u.id)
        return list(ids)

    def selected_crime_ids(self) -> List[int]:
        self._commit_page_selection()
        return list(sorted(self._selected_ids))

class ErfassenButton(discord.ui.View):
    def __init__(self, message: discord.Message):
        super().__init__(timeout=3600)
        self.message = message

    @discord.ui.button(label="Beweis erfassen", style=discord.ButtonStyle.primary, emoji="📝")
    async def erfassen(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("Nur Servermitglieder erlaubt.", ephemeral=True)
        if not is_user_allowed(interaction.user):
            return await interaction.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)
        if ALLOWED_EVIDENCE_CHANNEL_IDS and interaction.channel_id not in ALLOWED_EVIDENCE_CHANNEL_IDS:
            return await interaction.response.send_message("⚠️ Dieser Channel ist nicht freigegeben.", ephemeral=True)

        modal = BeweisModal(self.message, interaction.user)
        await interaction.response.send_modal(modal)

class EvidenceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if not message.attachments:
            return
        if ALLOWED_EVIDENCE_CHANNEL_IDS and message.channel.id not in ALLOWED_EVIDENCE_CHANNEL_IDS:
            return
        has_image = any(a.content_type and a.content_type.startswith("image/") for a in message.attachments)
        if not has_image:
            return
        try:
            reply = await message.reply(
                'Bild erkannt. Klicke auf "Beweis erfassen" um die Details einzutragen.',
                view=ErfassenButton(message),
                mention_author=False,
            )
            _PROMPT_BY_ORIGINAL[message.id] = reply.id
        except Exception:
            log.exception("reply failed")

    @app_commands.command(name="beweise", description="Zeigt Punkte der letzten 7 Tage.")
    async def beweise(self, interaction: discord.Interaction, nutzer: Optional[discord.Member] = None):
        await interaction.response.defer(ephemeral=True)
        member = nutzer or interaction.user
        pts, authored, involved = points_last_7_days(interaction.guild_id, member.id)
        embed = discord.Embed(title="Beweis-Punkte (letzte 7 Tage)", timestamp=dt.datetime.utcnow())
        embed.add_field(name="Gesamtpunkte", value=f"{pts:.1f}")
        embed.add_field(name="Als Einreicher", value=str(authored))
        embed.add_field(name="Als Beteiligter", value=str(involved))
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="diag", description="Zeigt Diagnoseinfos für die Beweis-Cog.")
    async def diag(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            crimes = fetch_crimes()
            txt = (
                f"Guild: {interaction.guild_id}\n"
                f"Erlaubte QUELL-Channels: {', '.join(str(x) for x in ALLOWED_EVIDENCE_CHANNEL_IDS) or '(alle)'}\n"
                f"Erlaubte Rollen: {', '.join(str(x) for x in ALLOWED_ROLE_IDS) or '(alle)'}\n"
                f"Anzahl Straftaten in DB: {len(crimes)}"
            )
            await interaction.followup.send(f"```ini\n{txt}\n```", ephemeral=True)
        except Exception:
            await interaction.followup.send(f"❌ DIAG-Fehler: {short_tb()}", ephemeral=True)

async def setup(bot: commands.Bot):
    await init_db()
    await bot.add_cog(EvidenceCog(bot))
    try:
        await replace_crimes([
            # Betäubungsmittelgesetz (BtMG)
            "BtMG: Herstellung von Betäubungsmitteln",
            "BtMG: Transport von Betäubungsmitteln",
            "BtMG: Besitz von Betäubungsmitteln",
            "BtMG: Verkauf von Betäubungsmitteln",
            "BtMG: Konsum von Betäubungsmitteln",

            # Strafgesetzbuch (StGB)
            "StGB: Mord",
            "StGB: Versuchter Mord",
            "StGB: Üble Nachrede",
            "StGB: Verleumdung",
            "StGB: Falsche Verdächtigung",
            "StGB: Diebstahl",
            "StGB: Raub",
            "StGB: Betrug",
            "StGB: Erschleichen von Leistungen",
            "StGB: Landfriedensbruch",
            "StGB: Urkundenfälschung",
            "StGB: Wucher",
            "StGB: Offenbaren von Staatsgeheimnissen",
            "StGB: Verletzung des höchstpersönlichen Lebensbereichs",
            "StGB: Strafvereitelung",
            "StGB: Beihilfe",
            "StGB: Hochverrat",

            # Waffengesetz (WaffG)
            "WaffG: Besitz illegaler Kurzwaffen",
            "WaffG: Besitz illegaler Langwaffen",
            "WaffG: Pistole ohne Waffenschein (Besitz)",
            "WaffG: Besitz von Staatswaffen",
            "WaffG: Besitz von Waffenteilen",
            "WaffG: Nutzung illegaler Kurzwaffen",
            "WaffG: Nutzung illegaler Langwaffen",
            "WaffG: Pistole ohne Waffenschein (Nutzung)",
            "WaffG: Nutzung von Staatswaffen",
            "WaffG: Einsatz legaler Waffe für Straftat",
            "WaffG: Führen von Pistolen ohne Begründung",
            "WaffG: Verkauf illegaler Waffen",
            "WaffG: Verkauf von Staatswaffen",
            "WaffG: Ankauf illegaler Waffen",
            "WaffG: Ankauf ohne Waffenschein",
            "WaffG: Ankauf von Staatswaffen",

            # Terrorismusgesetz (TSG)
            "TSG: Terroristische Straftat",
        ])
    except Exception:
        log.exception("seeding failed")
