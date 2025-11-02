from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

DATA_FILE = "absences.json"
TZ = ZoneInfo("Europe/Berlin")

ADMIN_ROLE_IDS = {1111111111111}

@dataclass
class Absence:
    user_id: int
    start: str
    end: str
    reason: Optional[str] = None

    def start_date(self) -> date:
        return date.fromisoformat(self.start)

    def end_date(self) -> date:
        return date.fromisoformat(self.end)

    def covers(self, d: date) -> bool:
        return self.start_date() <= d <= self.end_date()


@dataclass
class GuildData:
    channel_id: Optional[int] = None
    last_message_id: Optional[int] = None
    entries: List[Absence] = None
    command_channel_id: Optional[int] = None

    def to_dict(self):
        return {
            "channel_id": self.channel_id,
            "last_message_id": self.last_message_id,
            "entries": [asdict(e) for e in (self.entries or [])],
            "command_channel_id": self.command_channel_id,
        }

    @classmethod
    def from_dict(cls, d: dict):
        entries = [Absence(**e) for e in d.get("entries", [])]
        return cls(
            channel_id=d.get("channel_id"),
            last_message_id=d.get("last_message_id"),
            entries=entries,
            command_channel_id=d.get("command_channel_id"),
        )

def is_admin(member: discord.Member) -> bool:
    """Prüft, ob der Nutzer eine Rolle aus ADMIN_ROLE_IDS hat."""
    try:
        user_role_ids = {r.id for r in getattr(member, "roles", [])}
    except Exception:
        return False
    return bool(ADMIN_ROLE_IDS.intersection(user_role_ids))


def load_store() -> Dict[str, GuildData]:
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        raw = json.load(f)
    out: Dict[str, GuildData] = {}
    for gid, gd in raw.items():
        out[gid] = GuildData.from_dict(gd)
    return out


def save_store(store: Dict[str, GuildData]) -> None:
    serial = {gid: gd.to_dict() for gid, gd in store.items()}
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(serial, f, ensure_ascii=False, indent=2)


def ensure_guild(store: Dict[str, GuildData], guild_id: int) -> GuildData:
    key = str(guild_id)
    if key not in store:
        store[key] = GuildData(channel_id=None, last_message_id=None, entries=[])
    if store[key].entries is None:
        store[key].entries = []
    return store[key]


def iso_week_range(any_day: date) -> tuple[date, date]:
    weekday = any_day.isoweekday()
    monday = any_day - timedelta(days=weekday - 1)
    sunday = monday + timedelta(days=6)
    return monday, sunday


def days_in_week(any_day: date) -> List[date]:
    start, _ = iso_week_range(any_day)
    return [start + timedelta(days=i) for i in range(7)]


def format_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def parse_de_date(s: str) -> date:
    try:
        parts = s.strip().split(".")
        if len(parts) != 3:
            raise ValueError
        dd, mm, yyyy = parts
        return date(int(yyyy), int(mm), int(dd))
    except Exception:
        raise ValueError("Bitte Datum im Format TT.MM.JJJJ angeben, z. B. 30.10.2025")


def validate_range(von: str, bis: Optional[str]) -> tuple[date, date]:
    start = parse_de_date(von)
    end = parse_de_date(bis) if bis else start
    if end < start:
        raise ValueError("'bis' darf nicht vor 'von' liegen.")
    if (end - start).days > 180:
        raise ValueError("Der Zeitraum ist zu lang (max. 180 Tage).")
    return start, end


def build_week_embed(guild: discord.Guild, week_anchor: date, absences: List[Absence]) -> discord.Embed:
    week_days = days_in_week(week_anchor)
    week_no = week_anchor.isocalendar().week
    start, end = iso_week_range(week_anchor)

    emb = discord.Embed(
        title=f"Abwesenheiten - KW {week_no}",
        description=f"Zeitraum: {format_date(start)} bis {format_date(end)} (Europe/Berlin)",
        color=discord.Color.blurple(),
        timestamp=datetime.now(tz=TZ),
    )
    emb.set_footer(text="Liste wird taeglich um 01:00 Uhr aktualisiert")

    de_names = {
        "Monday": "Montag",
        "Tuesday": "Dienstag",
        "Wednesday": "Mittwoch",
        "Thursday": "Donnerstag",
        "Friday": "Freitag",
        "Saturday": "Samstag",
        "Sunday": "Sonntag",
    }

    for d in week_days:
        mentions: List[str] = []
        reasons: List[str] = []
        for entry in absences:
            if entry.covers(d):
                mentions.append(f"<@{entry.user_id}>")
                if entry.reason:
                    reasons.append(f"- <@{entry.user_id}>: {entry.reason}")
        day_name = d.strftime("%A")
        field_name = f"{de_names.get(day_name, day_name)} ({format_date(d)})"
        value = "-"
        if mentions:
            value = ", ".join(mentions)
            if reasons:
                value += "\n\nGruende:\n" + "\n".join(reasons)
        emb.add_field(name=field_name, value=value, inline=False)

    if absences:
        lines: List[str] = []
        for e in absences:
            r = f" - {e.reason}" if e.reason else ""
            lines.append(f"<@{e.user_id}>: {format_date(e.start_date())} bis {format_date(e.end_date())}{r}")
        emb.add_field(name="Aktive Zeiträume", value="\n".join(lines), inline=False)

    return emb

class AbsenceCog(commands.Cog):
    def __init__(self, bot: commands.Bot | commands.AutoShardedBot):
        self.bot = bot
        self.store: Dict[str, GuildData] = load_store()
        self.daily_update_task.start()

    def cog_unload(self):
        self.daily_update_task.cancel()
        save_store(self.store)

    @app_commands.command(name="abmeldung", description="Trage deine Abwesenheit im Format TT.MM.JJJJ ein")
    @app_commands.describe(von="Startdatum (TT.MM.JJJJ)", bis="Enddatum (TT.MM.JJJJ, optional)", grund="Optionaler Grund")
    async def abmeldung(self, interaction: discord.Interaction, von: str, bis: Optional[str] = None, grund: Optional[str] = None):
        if not interaction.guild:
            return await interaction.response.send_message("Dieser Befehl ist nur in Servern verfuegbar.", ephemeral=True)

        gd = ensure_guild(self.store, interaction.guild.id)
        if not is_admin(interaction.user) and gd.command_channel_id and interaction.channel and interaction.channel.id != gd.command_channel_id:
            return await interaction.response.send_message("Bitte nutze diesen Befehl im vorgesehenen Kanal.", ephemeral=True)

        try:
            start, end = validate_range(von, bis)
        except ValueError as e:
            return await interaction.response.send_message(str(e), ephemeral=True)

        new_entry = Absence(user_id=interaction.user.id, start=start.isoformat(), end=end.isoformat(), reason=grund)
        merged: List[Absence] = []
        for e in gd.entries:
            if e.user_id != new_entry.user_id:
                merged.append(e)
                continue
            if (date.fromisoformat(e.start) <= end + timedelta(days=1)) and (start - timedelta(days=1) <= date.fromisoformat(e.end)):
                start = min(start, date.fromisoformat(e.start))
                end = max(end, date.fromisoformat(e.end))
                if not grund and e.reason:
                    grund = e.reason
            else:
                merged.append(e)
        final = Absence(user_id=interaction.user.id, start=start.isoformat(), end=end.isoformat(), reason=grund)
        merged.append(final)
        gd.entries = merged
        save_store(self.store)

        await interaction.response.send_message(
            f"Abmeldung gespeichert: {format_date(final.start_date())} bis {format_date(final.end_date())}" + (f" - {grund}" if grund else ""),
            ephemeral=True,
        )
        await self.try_update_week_message(interaction.guild)

    @app_commands.command(name="abmeldung_loeschen", description="Loesche alle deine Abwesenheitszeitraeume")
    async def abmeldung_loeschen(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Nur auf Servern verfuegbar.", ephemeral=True)
        gd = ensure_guild(self.store, interaction.guild.id)
        if not is_admin(interaction.user) and gd.command_channel_id and interaction.channel and interaction.channel.id != gd.command_channel_id:
            return await interaction.response.send_message("Bitte nutze diesen Befehl im vorgesehenen Kanal.", ephemeral=True)
        before = len(gd.entries)
        gd.entries = [e for e in gd.entries if e.user_id != interaction.user.id]
        after = len(gd.entries)
        save_store(self.store)
        diff = before - after
        await interaction.response.send_message(f"Entfernt: {diff} Eintrag(e).", ephemeral=True)
        await self.try_update_week_message(interaction.guild)

    @app_commands.command(name="abmeldung_kanal", description="Setze den Ziel-Channel fuer die Wochenliste (nur Admin-Rollen)")
    @app_commands.describe(channel="Textkanal fuer die taegliche Wochenliste")
    async def abmeldung_kanal(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not interaction.guild:
            return await interaction.response.send_message("Nur auf Servern verfuegbar.", ephemeral=True)
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Nur fuer Admin-Rollen.", ephemeral=True)
        gd = ensure_guild(self.store, interaction.guild.id)
        gd.channel_id = channel.id
        save_store(self.store)
        await interaction.response.send_message(f"Kanal fuer Wochenliste gesetzt: {channel.mention}", ephemeral=True)
        await self.try_update_week_message(interaction.guild)

    @app_commands.command(name="abmeldung_befehlskanal", description="Setze den Kanal, in dem /abmeldung erlaubt ist (nur Admin-Rollen)")
    @app_commands.describe(channel="Textkanal fuer die Eingabe von Abmeldungen")
    async def abmeldung_befehlskanal(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not interaction.guild:
            return await interaction.response.send_message("Nur auf Servern verfuegbar.", ephemeral=True)
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Nur fuer Admin-Rollen.", ephemeral=True)
        gd = ensure_guild(self.store, interaction.guild.id)
        gd.command_channel_id = channel.id
        save_store(self.store)
        await interaction.response.send_message(f"Befehlskanal gesetzt: {channel.mention}", ephemeral=True)

    @tasks.loop(time=time(hour=1, minute=0, tzinfo=TZ))
    async def daily_update_task(self):
        for guild in self.bot.guilds:
            try:
                await self.try_update_week_message(guild)
            except Exception as e:
                print(f"[daily_update_task] Fehler bei Guild {guild.id}: {e}")

    @daily_update_task.before_loop
    async def before_daily_update(self):
        await self.bot.wait_until_ready()

    async def try_update_week_message(self, guild: discord.Guild):
        gd = ensure_guild(self.store, guild.id)
        if not gd.channel_id:
            return
        channel = guild.get_channel(gd.channel_id) or await guild.fetch_channel(gd.channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        today = datetime.now(tz=TZ).date()
        week_start, week_end = iso_week_range(today)
        active = [e for e in (gd.entries or []) if not (e.end_date() < week_start or e.start_date() > week_end)]
        embed = build_week_embed(guild, today, active)

        try:
            if gd.last_message_id:
                msg = await channel.fetch_message(gd.last_message_id)
                await msg.edit(embed=embed, content="")
                return
        except discord.NotFound:
            gd.last_message_id = None
        except Exception:
            pass

        sent = await channel.send(embed=embed)
        gd.last_message_id = sent.id
        save_store(self.store)


async def setup(bot: commands.Bot | commands.AutoShardedBot):
    await bot.add_cog(AbsenceCog(bot))
