from __future__ import annotations
import json
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands

@dataclass
class Config:
    LOG_CHANNEL_ID: int = 1111111111111111111
    PANEL_CHANNEL_ID: int = 1111111111111111111            
    APPROVAL_CHANNEL_ID: int = 1111111111111111111          

    RANK_TRACK: List[int] = field(default_factory=lambda: [
        1111111111111111111,
        1111111111111111111,
        1111111111111111111,
        1111111111111111111,
        1111111111111111111,
    ])

    LEADERSHIP_MAP: Dict[int, int] = field(default_factory=lambda: {
        1111111111111111111: 1111111111111111111,
        1111111111111111111: 1111111111111111111,
    })

    AUTO_ROLE_IDS: List[int] = field(default_factory=lambda: [
        1111111111111111111, 1111111111111111111
    ])

    DIENSTNUMMER_DATEI: str = "fib_numbers.json"
    DIENSTNUMMER_PREFIX: str = "FIB-"
    DIENSTNUMMER_PAD: int = 2

    HIRING_DB_FILE: str = "hiring_state.json"

CONFIG = Config()

def _load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def _db() -> dict:
    d = _load_json(CONFIG.HIRING_DB_FILE)
    d.setdefault("counter", 0)
    d.setdefault("approvals", {})
    _save_json(CONFIG.HIRING_DB_FILE, d)
    return d

def _new_token(payload: dict) -> str:
    d = _db()
    d["counter"] = int(d.get("counter", 0)) + 1
    token = f"h{int(time.time())}_{d['counter']}"
    d["approvals"][token] = payload
    _save_json(CONFIG.HIRING_DB_FILE, d)
    return token

def _get_token(token: str) -> Optional[dict]:
    return _db().get("approvals", {}).get(token)

def _pop_token(token: str) -> Optional[dict]:
    d = _db()
    payload = d.get("approvals", {}).pop(token, None)
    _save_json(CONFIG.HIRING_DB_FILE, d)
    return payload

async def _get_textlike_channel(bot: commands.Bot, guild: discord.Guild, chan_id: int) -> Optional[discord.abc.MessageableChannel]:
    ch = guild.get_channel(chan_id)
    if ch is None:
        try:
            ch = await bot.fetch_channel(chan_id)  
        except Exception:
            ch = None
    if isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ch
    return None

def _load_counter(path: str) -> int:
    return int(_load_json(path).get("counter", 0))

def _save_counter(path: str, value: int) -> None:
    _save_json(path, {"counter": int(value)})

def _next_dn() -> str:
    cur = _load_counter(CONFIG.DIENSTNUMMER_DATEI) + 1
    _save_counter(CONFIG.DIENSTNUMMER_DATEI, cur)
    return f"{CONFIG.DIENSTNUMMER_PREFIX}{str(cur).zfill(CONFIG.DIENSTNUMMER_PAD)}"

def _find_current_rank(member: discord.Member, rank_track: List[int]) -> Optional[discord.Role]:
    ids = set(rank_track)
    ranked = [r for r in member.roles if r.id in ids]
    if not ranked:
        return None
    return sorted(ranked, key=lambda r: r.position, reverse=True)[0]

async def apply_rank_change(
    interaction: discord.Interaction,
    member: discord.Member,
    new_rank: discord.Role,
    action: str,
    give_dn: bool,
    manual_dn: Optional[str] = None,   
):
    guild = interaction.guild
    assert guild is not None

    if not interaction.user.guild_permissions.manage_roles:
        await interaction.response.send_message("❌ Du benötigst **Rollen verwalten**.", ephemeral=True)
        return
    me = guild.me
    assert me is not None
    if not me.guild_permissions.manage_roles:
        await interaction.response.send_message("❌ Mir fehlt **Rollen verwalten**.", ephemeral=True)
        return
    if new_rank >= me.top_role:
        await interaction.response.send_message("❌ Die Zielrolle steht über meiner höchsten Rolle.", ephemeral=True)
        return

    old_rank = _find_current_rank(member, CONFIG.RANK_TRACK)
    to_remove = [r for r in member.roles if r.id in CONFIG.RANK_TRACK and r != new_rank]
    try:
        if to_remove:
            await member.remove_roles(*to_remove, reason=f"Rangwechsel ({action}) via Panel")
        if new_rank not in member.roles:
            await member.add_roles(new_rank, reason=f"Rangwechsel ({action}) via Panel")
    except discord.Forbidden:
        await interaction.response.send_message("❌ Rollen-Hierarchie verhindert das Ändern der Rollen.", ephemeral=True)
        return
    except Exception as e:
        await interaction.response.send_message(f"❌ Unerwarteter Fehler: {e}", ephemeral=True)
        return

    team_change_note = None
    team_role_to_add = CONFIG.LEADERSHIP_MAP.get(new_rank.id)
    team_roles_set = set(CONFIG.LEADERSHIP_MAP.values())

    if team_role_to_add:
        tr = guild.get_role(team_role_to_add)
        if tr and tr < me.top_role and tr not in member.roles:
            try:
                await member.add_roles(tr, reason="Leitungsebene erreicht")
                team_change_note = f"🟢 {member.mention} ist nun teil der **{tr.name}**."
            except Exception:
                pass

    has_any_leadership_rank = any(r.id in CONFIG.LEADERSHIP_MAP for r in member.roles)
    if not has_any_leadership_rank:
        to_remove_team = [r for r in member.roles if r.id in team_roles_set]
        if to_remove_team:
            try:
                await member.remove_roles(*to_remove_team, reason="Leitungsebene verlassen")
                removed_names = ", ".join(r.name for r in to_remove_team)
                team_change_note = f"🔴 {member.mention} ist kein teil mehr der **{removed_names}**."
            except Exception:
                pass

    dn_text: Optional[str] = None
    if give_dn:
        raw = (manual_dn or "").strip().upper()
        if raw:
            if raw.startswith(CONFIG.DIENSTNUMMER_PREFIX):
                dn_text = raw
            else:
                dn_text = f"{CONFIG.DIENSTNUMMER_PREFIX}{raw.zfill(CONFIG.DIENSTNUMMER_PAD)}"

        if dn_text:
            try:
                current = member.nick or member.display_name
                suffix = ""
                if "|" in current:
                    suffix = current.split("|", 1)[1].strip()
                new_nick = f"[{dn_text}]"
                if suffix:
                    new_nick += f" | {suffix}"
                await member.edit(nick=new_nick, reason="Dienstnummer gesetzt (Panel)")
            except Exception:
                pass

    log_ch = await _get_textlike_channel(interaction.client, guild, CONFIG.LOG_CHANNEL_ID)  
    if log_ch:
        color = discord.Color.green() if action == "up" else discord.Color.red()
        action_word = "befördert" if action == "up" else "degradiert"
        old_rank_mention = old_rank.mention if old_rank else "(kein Rang)"
        em = discord.Embed(
            title="📋 Rangänderung",
            description=f"{member.mention} wurde von {old_rank_mention} zu {new_rank.mention} **{action_word}**.",
            color=color,
        )
        if dn_text:
            em.add_field(name="Neue Dienstnummer", value=f"``{dn_text}``", inline=False)
        if team_change_note:
            em.add_field(name="Team-Änderung", value=team_change_note, inline=False)
        em.set_footer(text=f"Aktion von {interaction.user.display_name}")
        try:
            await log_ch.send(embed=em)
        except Exception:
            pass

    msg = f"✅ {member.mention} → {new_rank.mention}"
    if dn_text:
        msg += f" | DN: ``{dn_text}``"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


class HireDMView(discord.ui.View):
    def __init__(self, token: str):
        super().__init__(timeout=None)  
        self.add_item(HireOpenFormButton(token))

class HireOpenFormButton(discord.ui.Button):
    def __init__(self, token: str):
        super().__init__(label="Formular öffnen", style=discord.ButtonStyle.primary, custom_id=f"hire_open_{token}")
        self.token = token
    async def callback(self, interaction: discord.Interaction):
        if not _get_token(self.token):
            return await interaction.response.send_message("❌ Dieses Formular ist abgelaufen. Bitte wende dich an die Leitung.", ephemeral=True)
        await interaction.response.send_modal(HireDMModal(self.token))

class HireDMModal(discord.ui.Modal, title="Onboarding – Daten eintragen"):
    def __init__(self, token: str):
        super().__init__(timeout=None)
        self.token = token
        self.dn = discord.ui.TextInput(label="Dienstnummer (z. B. FIB-56)", placeholder="FIB-XX", required=True, max_length=16)
        self.codename = discord.ui.TextInput(label="Codename (optional)", placeholder="z. B. Phantom", required=False, max_length=32)
        self.add_item(self.dn)
        self.add_item(self.codename)

    async def on_submit(self, interaction: discord.Interaction):
        data = _get_token(self.token)
        if not data:
            return await interaction.response.send_message("❌ Vorgang abgelaufen.", ephemeral=True)

        guild = interaction.client.get_guild(data["guild_id"])  
        if not guild:
            return await interaction.response.send_message("❌ Server nicht gefunden.", ephemeral=True)

        # Member
        member: Optional[discord.Member] = None
        mid = data.get("member_id") or data.get("user_id")
        try:
            member = guild.get_member(mid) or await guild.fetch_member(mid)
        except Exception:
            pass

        dn_value = str(self.dn.value).strip().upper()
        if not dn_value.startswith(CONFIG.DIENSTNUMMER_PREFIX):
            return await interaction.response.send_message(f"❌ Bitte Dienstnummer im Format `{CONFIG.DIENSTNUMMER_PREFIX}XX` eingeben.", ephemeral=True)

        if member:
            try:
                await member.edit(nick=f"[{dn_value}]", reason="Onboarding: DN gesetzt")
                me = guild.me
                roles_to_add: List[discord.Role] = []
                for rid in (CONFIG.AUTO_ROLE_IDS + ([data.get("rank_id")] if data.get("rank_id") else [])):
                    r = guild.get_role(rid)
                    if r and me and r < me.top_role and not r.managed:
                        roles_to_add.append(r)
                roles_to_add = list({r.id: r for r in roles_to_add}.values())
                if roles_to_add:
                    await member.add_roles(*roles_to_add, reason="Onboarding: Auto-Rollen + Start-Rang")
            except Exception as e:
                print("Onboarding-Fehler (Rollen/Nick):", e)


        code = str(self.codename.value).strip()
        if code:
            token = _new_token({
                "guild_id": guild.id,
                "user_id": data["user_id"],
                "member_id": data.get("member_id"),
                "codename": code,
                "dn": dn_value,
            })
            ch = await _get_textlike_channel(interaction.client, guild, CONFIG.APPROVAL_CHANNEL_ID)  
            if not ch:
                ch = await _get_textlike_channel(interaction.client, guild, CONFIG.LOG_CHANNEL_ID)  
            if ch:
                emb = discord.Embed(
                    title="📝 Codename-Anfrage",
                    description=f"**Nutzer:** <@{data['user_id']}>\n**Dienstnummer:** `{dn_value}`\n**Codename:** `{code}`",
                    color=discord.Color.orange(),
                )
                await ch.send(embed=emb, view=CodenameApprovalView(token))

        try:
            log_ch = await _get_textlike_channel(interaction.client, guild, CONFIG.LOG_CHANNEL_ID)  
            if log_ch:
                rank_role = guild.get_role(data.get("rank_id")) if data.get("rank_id") else None
                emb = discord.Embed(
                    title="👤 Einstellung abgeschlossen",
                    description=(
                        f"Hiermit wird <@{data['user_id']}> **eingestellt**"
                        + (f" mit dem Rang {rank_role.mention}." if rank_role else ".")
                    ),
                    color=discord.Color.green(),
                )
                await log_ch.send(embed=emb)
        except Exception:
            pass

        await interaction.response.send_message("✅ Danke! Deine Daten wurden gespeichert.", ephemeral=True)

class CodenameApprovalView(discord.ui.View):
    def __init__(self, token: str):
        super().__init__(timeout=None)
        self.add_item(CodenameApproveButton(token))
        self.add_item(CodenameRejectButton(token))

class CodenameApproveButton(discord.ui.Button):
    def __init__(self, token: str):
        super().__init__(label="Ja", style=discord.ButtonStyle.success, custom_id=f"code_yes_{token}")
        self.token = token

    async def callback(self, interaction: discord.Interaction):
        data = _pop_token(self.token)
        if not data:
            return await interaction.response.send_message("❌ Anfrage ist nicht mehr gültig.", ephemeral=True)

        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("❌ Nur auf Servern nutzbar.", ephemeral=True)

        member: Optional[discord.Member] = None
        mid = data.get("member_id") or data.get("user_id")
        try:
            member = guild.get_member(mid) or await guild.fetch_member(mid)
        except Exception:
            pass

        if member:
            try:
                dn = data.get("dn", "")
                new_nick = f"[{dn}] | {data['codename']}" if dn else data['codename']
                await member.edit(nick=new_nick, reason="Codename genehmigt")
            except Exception as e:
                print("Fehler beim Setzen des Codenamens:", e)
            try:
                dm = await member.create_dm()
                await dm.send(f"✅ Dein Codename **{data['codename']}** wurde genehmigt.")
            except Exception:
                pass

        await interaction.response.edit_message(content="✅ Codename **genehmigt**.", view=None)

class CodenameRejectButton(discord.ui.Button):
    def __init__(self, token: str):
        super().__init__(label="Nein", style=discord.ButtonStyle.danger, custom_id=f"code_no_{token}")
        self.token = token

    async def callback(self, interaction: discord.Interaction):
        data = _pop_token(self.token)
        if not data:
            return await interaction.response.send_message("❌ Anfrage ist nicht mehr gültig.", ephemeral=True)

        await interaction.response.edit_message(content="❌ Codename **abgelehnt**.", view=None)

        user = interaction.client.get_user(data["user_id"]) or await interaction.client.fetch_user(data["user_id"])
        try:
            dm = await user.create_dm()
            await dm.send(f"❌ Dein Codename **{data['codename']}** wurde abgelehnt.")
        except Exception:
            pass

class UserPickView(discord.ui.View):
    def __init__(self, action: str):
        super().__init__(timeout=120)
        self.action = action
        self.add_item(UserSelect(self))

class UserSelect(discord.ui.UserSelect):
    def __init__(self, owner: UserPickView):
        super().__init__(placeholder="User auswählen …", min_values=1, max_values=1)
        self._owner = owner

    async def callback(self, interaction: discord.Interaction):
        member = interaction.guild.get_member(self.values[0].id)
        if not member:
            return await interaction.response.send_message("❌ Nutzer nicht gefunden.", ephemeral=True)

        if self._owner.action in ("up", "down"):
            next_view = RankPickView(action=self._owner.action, member_id=member.id, guild=interaction.guild)
            await interaction.response.edit_message(
                content=f"👤 Ziel: {member.mention}\nWähle jetzt den **neuen Rang** und ob eine **Dienstnummer** vergeben werden soll:",
                view=next_view
            )
        elif self._owner.action == "terminate":
            await interaction.response.send_modal(TerminationReasonModal(member_id=member.id))

class RankPickView(discord.ui.View):
    def __init__(self, action: str, member_id: int, guild: discord.Guild):
        super().__init__(timeout=180)
        self.action = action
        self.member_id = member_id
        self.selected_rank_id: Optional[int] = None
        self.give_dn: bool = False
        self.add_item(RankSelect(self, guild))
        self.add_item(DNSelect(self))
        self.add_item(ConfirmButton(self))

class RankSelect(discord.ui.Select):
    def __init__(self, owner: RankPickView, guild: discord.Guild):
        self._owner = owner
        options: List[discord.SelectOption] = []
        for rid in CONFIG.RANK_TRACK:
            role = guild.get_role(rid)
            if role:
                options.append(discord.SelectOption(label=role.name, value=str(role.id)))
        if not options:
            options = [discord.SelectOption(label="(Keine Rangrollen gefunden)", value="0")]
        super().__init__(placeholder="Neuen Rang wählen …", min_values=1, max_values=1, options=options)
    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "0":
            return await interaction.response.send_message("❌ Keine Rangrollen in CONFIG.RANK_TRACK gefunden.", ephemeral=True)
        self._owner.selected_rank_id = int(self.values[0])
        await interaction.response.defer()

class DNSelect(discord.ui.Select):
    def __init__(self, owner: RankPickView):
        self._owner = owner
        super().__init__(placeholder="Dienstnummer vergeben?", min_values=1, max_values=1, options=[
            discord.SelectOption(label="Nein", value="no", default=True),
            discord.SelectOption(label="Ja", value="yes"),
        ])
    async def callback(self, interaction: discord.Interaction):
        self._owner.give_dn = (self.values[0] == "yes")
        await interaction.response.defer()

class DNInputModal(discord.ui.Modal, title="Dienstnummer vergeben"):
    def __init__(self, member_id: int, rank_id: int, action: str):
        super().__init__(timeout=None)
        self.member_id = member_id
        self.rank_id = rank_id
        self.action = action
        self.dn = discord.ui.TextInput(
            label=f"Dienstnummer (z. B. 05 oder {CONFIG.DIENSTNUMMER_PREFIX}05)",
            placeholder="05",
            required=True,
            max_length=16
        )
        self.add_item(self.dn)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("❌ Nur auf Servern nutzbar.", ephemeral=True)

        member = guild.get_member(self.member_id)
        new_rank = guild.get_role(self.rank_id)
        if not member or not new_rank:
            return await interaction.response.send_message("❌ Nutzer oder Rolle nicht gefunden.", ephemeral=True)

        manual = str(self.dn.value).strip()
        await apply_rank_change(
            interaction=interaction,
            member=member,
            new_rank=new_rank,
            action=self.action,
            give_dn=True,
            manual_dn=manual,
        )
        try:
            if interaction.message:
                await interaction.message.edit(content="✅ erledigt.", view=None)
        except Exception:
            pass

class ConfirmButton(discord.ui.Button):
    def __init__(self, owner: RankPickView):
        super().__init__(label="Bestätigen", style=discord.ButtonStyle.primary)
        self._owner = owner
    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("❌ Nur auf Servern nutzbar.", ephemeral=True)
        member = guild.get_member(self._owner.member_id)
        if not member:
            return await interaction.response.send_message("❌ Nutzer nicht gefunden.", ephemeral=True)
        if not self._owner.selected_rank_id:
            return await interaction.response.send_message("❌ Bitte wähle zuerst einen Rang.", ephemeral=True)
        new_rank = guild.get_role(self._owner.selected_rank_id)
        if not new_rank:
            return await interaction.response.send_message("❌ Rolle nicht gefunden.", ephemeral=True)

        if self._owner.give_dn:
            return await interaction.response.send_modal(
                DNInputModal(member_id=member.id, rank_id=new_rank.id, action=self._owner.action)
            )

        await apply_rank_change(interaction, member, new_rank, self._owner.action, give_dn=False)
        try:
            await interaction.message.edit(content="✅ erledigt.", view=None)
        except Exception:
            pass

class TerminationReasonModal(discord.ui.Modal, title="Kündigung – Grund eingeben"):
    def __init__(self, member_id: int):
        super().__init__(timeout=None)
        self.member_id = member_id
        self.reason = discord.ui.TextInput(
            label="Kündigungsgrund",
            placeholder="Bitte den Grund kurz beschreiben …",
            required=True,
            max_length=300,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("❌ Nur auf Servern nutzbar.", ephemeral=True)
        member = guild.get_member(self.member_id)
        if not member:
            return await interaction.response.send_message("❌ Nutzer nicht gefunden.", ephemeral=True)

        to_remove_ids = set(CONFIG.RANK_TRACK) | set(CONFIG.LEADERSHIP_MAP.values()) | set(CONFIG.AUTO_ROLE_IDS)
        roles_to_remove = [r for r in member.roles if r.id in to_remove_ids]
        try:
            if roles_to_remove:
                await member.remove_roles(*roles_to_remove, reason=f"Kündigung ({self.reason.value})")
        except Exception as e:
            print("Kündigung – Fehler beim Entfernen von Rollen:", e)

        try:
            await member.edit(nick=None, reason="Kündigung: Nick zurückgesetzt")
        except Exception:
            pass

        log_ch = await _get_textlike_channel(interaction.client, guild, CONFIG.LOG_CHANNEL_ID)  
        if log_ch:
            emb = discord.Embed(
                title="⛔ Kündigung",
                description=f"{member.mention} wurde gekündigt.",
                color=discord.Color.red(),
            )
            emb.add_field(name="Grund", value=str(self.reason.value).strip() or "—", inline=False)
            try:
                await log_ch.send(embed=emb)
            except Exception:
                pass

        await interaction.response.send_message("✅ Kündigung durchgeführt.", ephemeral=True)

class RankPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
    @discord.ui.button(label="Befördern", style=discord.ButtonStyle.success, custom_id="rankpanel_up")
    async def promote(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not interaction.channel or interaction.channel.id != CONFIG.PANEL_CHANNEL_ID:
            return await interaction.response.send_message(f"❌ Dieses Panel darf nur in <#{CONFIG.PANEL_CHANNEL_ID}> benutzt werden.", ephemeral=True)
        await interaction.response.send_message("Wähle zuerst den **User**:", view=UserPickView("up"), ephemeral=True)
    @discord.ui.button(label="Degradieren", style=discord.ButtonStyle.danger, custom_id="rankpanel_down")
    async def demote(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not interaction.channel or interaction.channel.id != CONFIG.PANEL_CHANNEL_ID:
            return await interaction.response.send_message(f"❌ Dieses Panel darf nur in <#{CONFIG.PANEL_CHANNEL_ID}> benutzt werden.", ephemeral=True)
        await interaction.response.send_message("Wähle zuerst den **User**:", view=UserPickView("down"), ephemeral=True)
    @discord.ui.button(label="Einstellen", style=discord.ButtonStyle.primary, custom_id="rankpanel_hire")
    async def hire(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not interaction.channel or interaction.channel.id != CONFIG.PANEL_CHANNEL_ID:
            return await interaction.response.send_message(f"❌ Dieses Panel darf nur in <#{CONFIG.PANEL_CHANNEL_ID}> benutzt werden.", ephemeral=True)
        await interaction.response.send_modal(HireStartModal())
    @discord.ui.button(label="Kündigen", style=discord.ButtonStyle.secondary, custom_id="rankpanel_terminate")
    async def terminate(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not interaction.channel or interaction.channel.id != CONFIG.PANEL_CHANNEL_ID:
            return await interaction.response.send_message(f"❌ Dieses Panel darf nur in <#{CONFIG.PANEL_CHANNEL_ID}> benutzt werden.", ephemeral=True)
        await interaction.response.send_message("Wähle die **Person**:", view=UserPickView("terminate"), ephemeral=True)


class HireStartModal(discord.ui.Modal, title="Einstellen – Nutzer-ID angeben"):
    def __init__(self):
        super().__init__(timeout=None)
        self.user_id = discord.ui.TextInput(label="Discord-ID der Person", placeholder="z. B. 123456789012345678", required=True, max_length=20)
        self.add_item(self.user_id)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            target_id = int(str(self.user_id.value).strip())
        except ValueError:
            return await interaction.response.send_message("❌ Ungültige ID.", ephemeral=True)

        view = HireRankPickView(target_user_id=target_id, guild=interaction.guild)
        await interaction.response.send_message(
            f"👤 Ziel: <@{target_id}>\nWähle den **Start-Rang** und bestätige:",
            view=view, ephemeral=True
        )

class HireRankPickView(discord.ui.View):
    def __init__(self, target_user_id: int, guild: discord.Guild | None):
        super().__init__(timeout=300)
        self.target_user_id = target_user_id
        self.rank_id: Optional[int] = None
        self.add_item(HireRankSelect(self, guild))
        self.add_item(HireSendDMButton(self))

class HireRankSelect(discord.ui.Select):
    def __init__(self, owner: HireRankPickView, guild: discord.Guild | None):
        self._owner = owner
        options: List[discord.SelectOption] = []
        if guild:
            for rid in CONFIG.RANK_TRACK:
                role = guild.get_role(rid)
                if role:
                    options.append(discord.SelectOption(label=f"Start-Rang: {role.name}", value=str(role.id)))
        if not options:
            options = [discord.SelectOption(label="(Keine Rangrollen gefunden)", value="0")]
        super().__init__(placeholder="Start-Rang wählen …", min_values=1, max_values=1, options=options)
    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "0":
            return await interaction.response.send_message("❌ Keine Rangrollen in CONFIG.RANK_TRACK gefunden.", ephemeral=True)
        self._owner.rank_id = int(self.values[0])
        await interaction.response.defer()

class HireSendDMButton(discord.ui.Button):
    def __init__(self, owner: HireRankPickView):
        super().__init__(label="DM verschicken", style=discord.ButtonStyle.primary)
        self._owner = owner

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("❌ Nur auf Servern nutzbar.", ephemeral=True)
        if not self._owner.rank_id:
            return await interaction.response.send_message("❌ Bitte wähle einen **Start-Rang**.", ephemeral=True)

        member = guild.get_member(self._owner.target_user_id)
        user = member or await interaction.client.fetch_user(self._owner.target_user_id)

        token = _new_token({
            "guild_id": guild.id,
            "user_id": user.id,
            "member_id": getattr(member, "id", None),
            "rank_id": self._owner.rank_id,
        })

        # DM
        try:
            dm = await user.create_dm()
            em = discord.Embed(
                title="📋 FIB Onboarding",
                description=(
                    "Bitte trage deine **Dienstnummer** ein (Format z. B. `FIB-56`).\n"
                    "Optional kannst du einen **Codenamen** anfragen (Leitung entscheidet).\n\n"
                    "Dein Start-Rang wird nach dem Absenden vergeben."
                ),
                color=discord.Color.blurple()
            )
            await dm.send(embed=em, view=HireDMView(token))
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Konnte keine DM senden (DMs deaktiviert).", ephemeral=True)

        await interaction.response.edit_message(content=f"✅ DM an <@{user.id}> gesendet.", view=None)


class RankManager(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_view(RankPanelView())
        data = _db()
        for token in list(data.get("approvals", {}).keys()):
            self.bot.add_view(HireDMView(token))
            self.bot.add_view(CodenameApprovalView(token))

    @app_commands.default_permissions(manage_roles=True)
    @app_commands.command(name="rangpanel", description="Sendet das Up-/Down-/Einstellen-/Kündigen-Panel in den festen Kanal.")
    async def send_panel(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Nur auf Servern nutzbar.", ephemeral=True)

        target = await _get_textlike_channel(interaction.client, interaction.guild, CONFIG.PANEL_CHANNEL_ID)  # type: ignore
        if not target:
            return await interaction.response.send_message("❌ PANEL_CHANNEL_ID ist kein Textkanal/Thread oder nicht erreichbar.", ephemeral=True)

        embed = discord.Embed(
            title="Rang- & Onboarding-Panel",
            description=(
                "**Befördern/Degradieren:** Rolle ändern, optional Dienstnummer vergeben (manuelle Eingabe).\n"
                "**Einstellen:** DM-Formular an Bewerber schicken; Log erst nach erfolgreichem Onboarding. "
                "Codename (optional) wird über den Leitungskanal freigegeben.\n"
                "**Kündigen:** Freitextgrund eingeben – alle FIB-Rollen (Rang/Team/Auto) werden entfernt, Nick zurückgesetzt."
            ),
            color=discord.Color.blurple(),
        ).set_footer(text="FIB Management")

        await target.send(embed=embed, view=RankPanelView())

        if interaction.channel_id != CONFIG.PANEL_CHANNEL_ID:
            await interaction.response.send_message(f"✅ Panel in <#{CONFIG.PANEL_CHANNEL_ID}> gepostet.", ephemeral=True)
        else:
            await interaction.response.send_message("✅ Panel aktualisiert.", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(RankManager(bot))
