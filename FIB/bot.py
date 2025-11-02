import os
import sys
import asyncio
import traceback
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands
from dotenv import load_dotenv, find_dotenv


dotenv_path = find_dotenv(filename=".env", usecwd=True)
load_dotenv(dotenv_path=dotenv_path, override=True)

TOKEN = os.getenv("TOKEN") or os.getenv("DISCORD_TOKEN")
if not TOKEN:
    raise SystemExit("❌ Kein TOKEN gefunden. Bitte TOKEN=... oder DISCORD_TOKEN=... in .env eintragen.")

COMMAND_PREFIX = os.getenv("COMMAND_PREFIX", "!")


intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True


bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents)


INITIAL_EXTENSIONS = [
    "cogs.sanktion",

]


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    print("🛑 AppCommandError:", repr(error))
    traceback.print_exc()
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "❌ Ein Fehler ist aufgetreten. Details stehen in den Logs.",
                ephemeral=True
            )
        else:
            await interaction.followup.send(
                "❌ Ein Fehler ist aufgetreten. Details stehen in den Logs.",
                ephemeral=True
            )
    except Exception:
        traceback.print_exc()


@bot.event
async def setup_hook():
    for ext in INITIAL_EXTENSIONS:
        try:
            await bot.load_extension(ext)
            print(f"✅ Cog (Liste) geladen: {ext.split('.')[-1]}")
        except Exception as e:
            print(f"⚠️ Konnte {ext} nicht laden: {e}", file=sys.stderr)

    cogs_dir = Path("./cogs")
    if not cogs_dir.exists():
        print("⚠️ Kein 'cogs'-Ordner gefunden (überspringe Auto-Laden).")
        return

    for file in cogs_dir.iterdir():
        if file.is_file() and file.suffix == ".py" and not file.name.startswith("_"):
            mod_name = f"cogs.{file.stem}"
            if mod_name in bot.extensions:
                continue
            try:
                await bot.load_extension(mod_name)
                print(f"✅ Cog (auto) geladen: {file.stem}")
            except Exception as e:
                print(f"⚠️ Fehler beim Laden von {mod_name}: {e}", file=sys.stderr)


@bot.event
async def on_ready():
    print(f"✅ Eingeloggt als {bot.user} (ID: {bot.user.id})")
    try:
        synced = await bot.tree.sync()
        print(f"📌 Slash-Commands synchronisiert: {len(synced)}")
    except Exception:
        traceback.print_exc()

    try:
        if hasattr(bot, "ensure_panel_message"):
            msg = await bot.ensure_panel_message(bot)
            print(f"📌 Panel aktiv in #{msg.channel} (ID {msg.id})")
    except Exception:
        traceback.print_exc()

    print("🎮 Bot ist bereit.")


def main():
    bot.run(TOKEN)

if __name__ == "__main__":
    main()
