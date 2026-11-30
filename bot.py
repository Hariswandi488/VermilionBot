import io
import os
import json
import logging
import pathlib

import discord
from discord import app_commands
from dotenv import load_dotenv

import asyncio

import schem
import stackview
import stacks

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

# ---------------------------------------------------------------
# CONFIG
# nama role (huruf besar/kecil bebas) -> (teks, simbol)
# Hasil nickname: "<teks> <simbol> <nama>"  contoh: Builder ⚒ Haris
# Prioritas ngikutin urutan role di Discord (paling atas menang).
# Role yang gak ada di sini gak akan disentuh.
# ---------------------------------------------------------------
ROLE_STYLE = {
    "admin":     ("Admin",     "✦"),
    "moderator": ("Moderator", "⚔"),
    "editor":    ("Editor",    "✎"),
    "builders":  ("Builder",   "⚒"),
    "resources": ("Resource",  "⛏"),
    "donatur":   ("Donatur",   "♥"),
    "member":    ("Member",    "❖"),
}

# Kalau command baru gak muncul di Discord, isi ID server lu di sini (angka).
# Command bakal langsung muncul di server itu, tapi cuma di server itu.
# 0 = daftar global (default, bisa telat muncul).
# Cara dapetin ID: Discord Settings > Advanced > nyalain Developer Mode,
# lalu klik kanan nama server > Copy Server ID.
GUILD_ID = 0

# True = pas bot nyala, otomatis sync semua member di semua server bot ini.
# False = cuma jalan kalau lu ketik /sync_nicknames
AUTO_SYNC_ON_START = False
# ---------------------------------------------------------------

BACKUP_FILE = pathlib.Path(__file__).with_name("nick_backup.json")


def load_backup():
    try:
        return json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_backup(data):
    BACKUP_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


backup = load_backup()  # {guild_id: {user_id: nickname_asli_atau_null}}

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nickbot")

intents = discord.Intents.default()
intents.members = True  # wajib aktifin "Server Members Intent" di Developer Portal


class NickBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        stackview.restore_views(self)
        try:
            if GUILD_ID:
                guild = discord.Object(id=GUILD_ID)
                self.tree.copy_global_to(guild=guild)
                self.tree.clear_commands(guild=None)   # kosongin daftar global biar gak dobel
                await self.tree.sync()
                synced = await self.tree.sync(guild=guild)
                log.info("Mode server tunggal (ID %s)", GUILD_ID)
            else:
                synced = await self.tree.sync()
            log.info("Command ke-sync ke Discord: %s", ", ".join("/" + c.name for c in synced))
        except Exception:
            log.exception("GAGAL sync command ke Discord")


bot = NickBot()

# semua prefix yang mungkin ("Builder ⚒ "), dipakai buat buang prefix lama
# biar gak jadi dobel. Diurutkan dari yang terpanjang.
KNOWN_PREFIXES = sorted(
    (f"{text} {symbol} " for text, symbol in ROLE_STYLE.values()),
    key=len,
    reverse=True,
)


def get_style(member: discord.Member):
    for role in sorted(member.roles, key=lambda r: r.position, reverse=True):
        if role.is_default():
            continue
        style = ROLE_STYLE.get(role.name.lower())
        if style:
            return style
    return None


def get_base_name(member: discord.Member) -> str:
    name = member.nick or member.global_name or member.name
    changed = True
    while changed:  # buang prefix lama (juga kalau sempat dobel)
        changed = False
        for p in KNOWN_PREFIXES:
            if name.lower().startswith(p.lower()):
                name = name[len(p):]
                changed = True
                break
    return name.strip() or (member.global_name or member.name)


def build_nick(member: discord.Member):
    style = get_style(member)
    if not style:
        return None
    text, symbol = style
    head = f"{text} {symbol} "
    base = get_base_name(member)[: 32 - len(head)]  # limit nickname Discord = 32
    return head + base


async def apply_nick(member: discord.Member) -> str:
    if member.bot:
        return "skip (bot)"
    if member.id == member.guild.owner_id:
        return "skip (owner server, gak bisa diubah bot)"
    new_nick = build_nick(member)
    if new_nick is None:
        return "skip (gak punya role yang ada di config)"
    if new_nick == member.nick:
        return "no change"

    gkey, ukey = str(member.guild.id), str(member.id)
    added = False
    if ukey not in backup.setdefault(gkey, {}):
        backup[gkey][ukey] = member.nick  # None = dulunya gak punya nickname
        save_backup(backup)
        added = True
    try:
        await member.edit(nick=new_nick, reason="Nickname by role (command)")
        log.info("%s -> %s", member, new_nick)
        return f"ok -> {new_nick}"
    except discord.Forbidden:
        result = "forbidden (role bot harus di atas role member ini)"
    except discord.HTTPException as e:
        result = f"error {e}"
    log.warning("%s: %s", member, result)
    if added:
        backup[gkey].pop(ukey, None)
        save_backup(backup)
    return result


async def sync_guild(guild: discord.Guild):
    changed = failed = 0
    async for m in guild.fetch_members(limit=None):
        result = await apply_nick(m)
        if result.startswith("ok"):
            changed += 1
        elif result.startswith(("forbidden", "error")):
            failed += 1
    return changed, failed


async def restore_member(guild: discord.Guild, user_id: str) -> str:
    gkey = str(guild.id)
    if user_id not in backup.get(gkey, {}):
        return "no backup"
    try:
        member = await guild.fetch_member(int(user_id))
        await member.edit(nick=backup[gkey][user_id], reason="Restore nickname")
    except discord.NotFound:
        pass  # sudah keluar server, bersihin aja datanya
    except (discord.Forbidden, discord.HTTPException):
        return "failed"
    backup[gkey].pop(user_id, None)
    save_backup(backup)
    return "restored"


@bot.event
async def on_ready():
    log.info("Login sebagai %s (id %s)", bot.user, bot.user.id)
    if AUTO_SYNC_ON_START:
        for guild in bot.guilds:
            changed, failed = await sync_guild(guild)
            log.info("Auto-sync %s: berubah %d, gagal %d", guild.name, changed, failed)


admin_only = app_commands.default_permissions(administrator=True)


@bot.tree.command(name="preview_nicknames", description="Lihat dulu hasilnya, TANPA mengubah apa pun")
@admin_only
@app_commands.guild_only()
async def preview_nicknames(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    lines = []
    async for m in interaction.guild.fetch_members(limit=None):
        if m.bot or m.id == interaction.guild.owner_id:
            continue
        new = build_nick(m)
        if new and new != m.nick:
            lines.append(f"{m.display_name}  ->  {new}")
    text = "\n".join(lines) or "Gak ada yang perlu diubah."
    if len(text) > 1800:
        text = text[:1800] + f"\n... (total {len(lines)} member)"
    await interaction.followup.send(f"```\n{text}\n```", ephemeral=True)


@bot.tree.command(name="sync_nicknames", description="Format nickname semua member (atau satu member) sesuai role")
@app_commands.describe(member="Kosongin = semua member")
@admin_only
@app_commands.guild_only()
async def sync_nicknames(interaction: discord.Interaction, member: discord.Member | None = None):
    await interaction.response.defer(ephemeral=True)
    if member:
        result = await apply_nick(member)
        await interaction.followup.send(f"{member.display_name}: {result}", ephemeral=True)
        return
    changed, failed = await sync_guild(interaction.guild)
    await interaction.followup.send(f"Selesai. Berubah: {changed}, gagal: {failed}", ephemeral=True)


@bot.tree.command(name="restore_nicknames", description="Balikin nickname ke sebelum bot ubah (satu member atau semua)")
@app_commands.describe(member="Kosongin = restore SEMUA member")
@admin_only
@app_commands.guild_only()
async def restore_nicknames(interaction: discord.Interaction, member: discord.Member | None = None):
    await interaction.response.defer(ephemeral=True)
    if member:
        result = await restore_member(interaction.guild, str(member.id))
        await interaction.followup.send(f"{member.display_name}: {result}", ephemeral=True)
        return
    restored = failed = 0
    for ukey in list(backup.get(str(interaction.guild.id), {})):
        result = await restore_member(interaction.guild, ukey)
        if result == "restored":
            restored += 1
        elif result == "failed":
            failed += 1
    await interaction.followup.send(f"Restore selesai. Berhasil: {restored}, gagal: {failed}", ephemeral=True)


SCHEM_EXT = (".litematic", ".schem", ".nbt", ".schematic")
TEXT_EXT = (".txt", ".csv")


@bot.tree.command(name="materials", description="Hitung material dari file schematic, hasilnya dalam bentuk stack")
@app_commands.describe(
    file="File build (.litematic / .schem / .nbt) atau file material list (.txt / .csv)",
    kolom="Cuma buat file .txt/.csv: pakai kolom Total atau Missing",
)
@app_commands.choices(kolom=[
    app_commands.Choice(name="Total", value="total"),
    app_commands.Choice(name="Missing", value="missing"),
])
async def materials_cmd(interaction: discord.Interaction, file: discord.Attachment,
                    kolom: app_commands.Choice[str] | None = None):
    await interaction.response.defer()
    name = file.filename.lower()
    if file.size > 100_000_000:
        await interaction.followup.send("File kegedean.")
        return
    data = await file.read()
    info = ""
    try:
        if name.endswith(SCHEM_EXT):
            # dijalanin di thread terpisah biar bot gak nge-freeze kalau build-nya gede
            rows, info = await asyncio.to_thread(schem.read_schematic, data)
        elif name.endswith(TEXT_EXT):
            rows = stacks.parse_material_list(data.decode("utf-8", errors="replace"),
                                              kolom.value if kolom else "total")
        else:
            await interaction.followup.send("Format gak didukung. Pakai .litematic, .schem, .nbt, .txt, atau .csv.")
            return
    except schem.SchemError as e:
        await interaction.followup.send(f"Gagal baca file: {e}")
        return
    except Exception:
        log.exception("Error di /materials")
        await interaction.followup.send("Gagal baca file itu (format gak sesuai).")
        return
    if not rows:
        await interaction.followup.send("Gak ada blok/item yang kebaca dari file itu.")
        return
    rows = [(n, c) for n, c in rows if c > 0]
    if not rows:
        await interaction.followup.send("Gak ada blok/item yang kebaca dari file itu.")
        return
    await stackview.send_stack(interaction, file.filename, info, rows)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN belum diisi di file .env")
    bot.run(TOKEN)
