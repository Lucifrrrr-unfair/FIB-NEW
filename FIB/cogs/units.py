from __future__ import annotations
import asyncio
import json
import os
import re
from dataclasses import dataclass, asdict
from typing import Dict, Optional
from datetime import datetime
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())

def _parse_role_ids(raw: str) -> set[int]:
    """Nimmt Komma/Whitespace/Semikolon-getrennte Werte, auch <@&123>."""
    ids: set[int] = set()
    for token in re.split(r"[,\s;]+", raw or ""):
        token = token.strip()
        if not token:
            continue
        m = re.search(r"(\d{5,30})", token)  
        if m:
            try:
                ids.add(int(m.group(1)))
            except ValueError:
                pass
    return ids

ADMIN_ROLE_IDS: set[int] = _parse_role_ids(os.getenv("ADMIN_ROLE_IDS", ""))
UNITS_DEBUG: bool = os.getenv("UNITS_DEBUG", "1") == "1"  
UNITS_ALLOW_ADMIN: bool = os.getenv("UNITS_ALLOW_ADMIN", "1") == "1"

if UNITS_DEBUG:
    print(f"[units] DEBUG: ADMIN_ROLE_IDS={sorted(ADMIN_ROLE_IDS)} "
          f"(ALLOW_ADMIN={UNITS_ALLOW_ADMIN})")

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "data")
CONFIG_FILE = os.path.join(CONFIG_DIR, "units_config.json")

def _ensure_storage():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f)

@dataclass
class GuildConfig:
    guild_id: int
    channel_id: Optional[int] = None
    message_id: Optional[int] = None
    unit_roles: Dict[str, int] = None

    def to_dict(self):
        d = asdict(self)
        d["unit_roles"] = {k: int(v) for k, v in (self.unit_roles or {}).items()}
        return d

    @staticmethod
    def from_dict(data: dict) -> "GuildConfig":
        return GuildConfig(
            guild_id=int(data["guild_id"]),
            channel_id=data.get("channel_id"),
            message_id=data.get("message_id"),
            unit_roles={k: int(v) for k, v in data.get("unit_roles", {}).items()},
        )

class ConfigStore:
    def __init__(self):
        _ensure_storage()
        self._lock = asyncio.Lock()
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            try:
                self._store = json.load(f)
            except json.JSONDecodeError:
                self._store = {}

    async def get(self, guild_id: int) -> GuildConfig:
        async with self._lock:
            raw = self._store.get(str(guild_id))
            if raw is None:
                cfg = GuildConfig(guild_id=guild_id, unit_roles={})
                self._store[str(guild_id)] = cfg.to_dict()
                await self._persist()
                return cfg
            return GuildConfig.from_dict(raw)

    async def set(self, cfg: GuildConfig):
        async with self._lock:
            self._store[str(cfg.guild_id)] = cfg.to_dict()
            await self._persist()

    async def _persist(self):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self._store, f, indent=2, ensure_ascii=False)

def _has_admin_access(interaction: discord.Interaction) -> bool:
    user = interaction.user
    if not isinstance(user, discord.Member):
        return False

    if UNITS_ALLOW_ADMIN and getattr(user.guild_permissions, "administrator", False):
        if UNITS_DEBUG:
            print(f"[units] DEBUG: {user} hat Administrator-Permission -> erlaubt")
        return True

    user_role_ids = {r.id for r in getattr(user, "roles", [])}
    allowed = bool(ADMIN_ROLE_IDS & user_role_ids)

    if UNITS_DEBUG:
        print(f"[units] DEBUG: caller={user} ({user.id}) roles={sorted(user_role_ids)} "
              f"∩ admin={sorted(ADMIN_ROLE_IDS)} -> {allowed}")

    return allowed

def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if _has_admin_access(interaction):
            return True
        raise app_commands.CheckFailure("Du hast keine Berechtigung, diesen Befehl zu benutzen.")
    return app_commands.check(predicate)

class UnitsRoster(commands.Cog):
    """Listet Mitglieder je Unit-Rolle in einem Embed und hält es aktuell."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = ConfigStore()
        self._update_tasks: Dict[int, asyncio.Task] = {}
        self._update_delay = 2.0  

    async def cog_load(self):
        if self.bot.guilds:
            await asyncio.gather(*(self.update_message(g) for g in self.bot.guilds))

    async def cog_unload(self):
        for t in self._update_tasks.values():
            if t and not t.done():
                t.cancel()
        self._update_tasks.clear()

    async def build_embed(self, guild: discord.Guild, cfg: GuildConfig) -> discord.Embed:
        embed = discord.Embed(title="Unit Übersicht", color=discord.Color.blurple())

        now_berlin = datetime.now(ZoneInfo("Europe/Berlin"))
        absolute_berlin = now_berlin.strftime("%d.%m.%Y, %H:%M Uhr")

        if not cfg.unit_roles:
            embed.add_field(
                name="Noch keine Units gesetzt",
                value="Nutze `/units setrole <unit> <rolle>` um eine Unit zu verknüpfen (z.B. CID, GTF, SIT).",
                inline=False,
            )
            embed.set_footer(text=f"Stand: {absolute_berlin}")
            return embed

        for unit_name, role_id in cfg.unit_roles.items():
            role = guild.get_role(role_id)
            if role is None:
                value = "*(Rolle nicht gefunden – bitte neu setzen)*"
                count = 0
            else:
                members = sorted(role.members, key=lambda m: (-(m.top_role.position), m.display_name.lower()))
                count = len(members)
                value = "\n".join(f"• {m.mention}" for m in members) if members else "— (keine Mitglieder)"
            embed.add_field(name=f"{unit_name} ({count})", value=value, inline=False)

        embed.set_footer(text=f"Stand: {absolute_berlin}")
        return embed

    async def _fetch_or_create_message(self, guild: discord.Guild, cfg: GuildConfig) -> Optional[discord.Message]:
        if not cfg.channel_id:
            return None
        channel = guild.get_channel(cfg.channel_id)
        if not isinstance(channel, discord.TextChannel):
            return None

        msg: Optional[discord.Message] = None
        if cfg.message_id:
            try:
                msg = await channel.fetch_message(cfg.message_id)
            except discord.NotFound:
                msg = None

        if msg is None:
            embed = await self.build_embed(guild, cfg)
            msg = await channel.send(embed=embed)
            cfg.message_id = msg.id
            await self.store.set(cfg)

        return msg

    async def update_message(self, guild: discord.Guild):
        cfg = await self.store.get(guild.id)
        msg = await self._fetch_or_create_message(guild, cfg)
        if msg is None:
            return
        embed = await self.build_embed(guild, cfg)
        try:
            await msg.edit(embed=embed)
        except discord.Forbidden:
            pass

    def _schedule_update(self, guild: discord.Guild):
        task = self._update_tasks.get(guild.id)
        if task and not task.done():
            task.cancel()
        self._update_tasks[guild.id] = self.bot.loop.create_task(self._delayed_update(guild))

    async def _delayed_update(self, guild: discord.Guild):
        try:
            await asyncio.sleep(self._update_delay)
            await self.update_message(guild)
        except asyncio.CancelledError:
            return

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.guild != after.guild:
            return
        cfg = await self.store.get(after.guild.id)
        if not cfg.unit_roles:
            return
        before_ids = {r.id for r in before.roles}
        after_ids = {r.id for r in after.roles}
        changed = before_ids ^ after_ids
        if any(role_id in changed for role_id in cfg.unit_roles.values()):
            self._schedule_update(after.guild)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        cfg = await self.store.get(member.guild.id)
        if cfg.unit_roles:
            self._schedule_update(member.guild)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        cfg = await self.store.get(member.guild.id)
        if cfg.unit_roles:
            self._schedule_update(member.guild)

    roster = app_commands.Group(name="units", description="Unit-Roster verwalten")

    @roster.command(name="setchannel", description="Kanal (und Nachricht) für das Roster-Embed festlegen")
    @admin_only()
    async def set_channel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await interaction.response.defer(ephemeral=True)
        cfg = await self.store.get(interaction.guild_id)
        cfg.channel_id = channel.id
        cfg.message_id = None
        await self.store.set(cfg)
        await self.update_message(interaction.guild)
        await interaction.followup.send(
            f"Kanal gesetzt: {channel.mention}. Embed wurde erstellt/aktualisiert.",
            ephemeral=True,
        )

    @roster.command(name="setrole", description="Unit-Namen mit einer Rolle verknüpfen (z.B. CID -> @CID)")
    @admin_only()
    async def set_role(self, interaction: discord.Interaction, unit_name: str, role: discord.Role):
        unit_name = unit_name.strip()
        cfg = await self.store.get(interaction.guild_id)
        cfg.unit_roles[unit_name] = role.id
        await self.store.set(cfg)
        await self.update_message(interaction.guild)
        await interaction.response.send_message(
            f"Unit **{unit_name}** wurde mit Rolle {role.mention} verknüpft.",
            ephemeral=True,
        )

    @roster.command(name="delrole", description="Unit-Verknüpfung entfernen")
    @admin_only()
    async def del_role(self, interaction: discord.Interaction, unit_name: str):
        cfg = await self.store.get(interaction.guild_id)
        existed = cfg.unit_roles.pop(unit_name, None)
        await self.store.set(cfg)
        await self.update_message(interaction.guild)
        await interaction.response.send_message(
            f"Unit **{unit_name}** {'entfernt' if existed else 'war nicht gesetzt'}.",
            ephemeral=True,
        )

    @roster.command(name="refresh", description="Roster-Embed jetzt aktualisieren")
    @admin_only()
    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.update_message(interaction.guild)
        await interaction.followup.send("Roster wurde aktualisiert.", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(UnitsRoster(bot))
