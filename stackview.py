"""Tampilan interaktif buat hasil /stack: centang block yang udah kekumpul,
ganti block jadi block lain, pindah halaman. Semuanya ngedit pesan yang sama.
State disimpan ke stack_state.json, jadi tetap jalan walau bot di-restart.
"""
import json
import logging
import math
import pathlib

import discord

import schem
import stacks

log = logging.getLogger("nickbot")

STATE_FILE = pathlib.Path(__file__).with_name("stack_state.json")
PAGE_SIZE = 20      # item per halaman (maks 25 karena batas menu Discord)
MAX_SAVED = 30      # berapa daftar terakhir yang disimpan
COLOR = 0xE34234    # vermilion

_registry = {}      # {message_id(str): dict state}


def key_of(name: str) -> str:
    return name.strip().lower()[:100]


# ---------------------------------------------------------------
# Penyimpanan
# ---------------------------------------------------------------
def load_registry():
    try:
        _registry.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, json.JSONDecodeError):
        pass


def save_state(state):
    if state.message_id is None:
        return
    _registry[str(state.message_id)] = state.to_dict()
    while len(_registry) > MAX_SAVED:
        _registry.pop(next(iter(_registry)))
    try:
        STATE_FILE.write_text(json.dumps(_registry, ensure_ascii=False), encoding="utf-8")
    except OSError:
        log.exception("Gagal nyimpen stack_state.json")


# ---------------------------------------------------------------
# State (logika murni, gak tergantung Discord)
# ---------------------------------------------------------------
class StackState:
    def __init__(self, filename, info, items, repl=None, checked=None, page=0, message_id=None):
        self.filename = filename
        self.info = info
        self.items = [(n, int(c)) for n, c in items]   # (nama asli, jumlah)
        self.repl = dict(repl or {})                    # nama asli -> nama pengganti
        self.checked = set(checked or [])               # key nama (setelah diganti)
        self.page = page
        self.message_id = message_id

    def to_dict(self):
        return {"filename": self.filename, "info": self.info, "items": self.items,
                "repl": self.repl, "checked": sorted(self.checked), "page": self.page}

    @classmethod
    def from_dict(cls, d, message_id=None):
        return cls(d["filename"], d.get("info", ""), d["items"], d.get("repl"),
                   d.get("checked"), d.get("page", 0), message_id)

    def effective(self, orig):
        return self.repl.get(orig, orig)

    def rows(self):
        groups = {}
        for orig, count in self.items:
            name = self.effective(orig)
            g = groups.setdefault(key_of(name), {"key": key_of(name), "name": name,
                                                 "count": 0, "origs": [], "members": []})
            g["count"] += count
            g["members"].append(orig)
            if orig != name and orig not in g["origs"]:
                g["origs"].append(orig)
        rows = sorted(groups.values(), key=lambda g: -g["count"])
        for r in rows:
            r["size"] = stacks.stack_size(r["name"])
            r["done"] = r["key"] in self.checked
        return rows

    @staticmethod
    def page_count(rows):
        return max(1, math.ceil(len(rows) / PAGE_SIZE))

    def page_rows(self, rows):
        pages = self.page_count(rows)
        self.page = min(max(self.page, 0), pages - 1)
        return rows[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]

    # ----- aksi -----
    def set_page_checks(self, page_keys, selected):
        self.checked = (self.checked - set(page_keys)) | set(selected)

    def reset_checks(self):
        self.checked.clear()

    def swap(self, asal: str, baru: str):
        """Return (ok, pesan). Baru kosong = batalin penggantian."""
        q = key_of(asal)
        if not q:
            return False, "Isi dulu block yang mau diganti."
        rows = self.rows()
        exact = [r for r in rows if r["key"] == q or any(key_of(o) == q for o in r["origs"])]
        found = exact or [r for r in rows
                          if q in r["key"] or any(q in key_of(o) for o in r["origs"])]
        if not found:
            return False, f"Gak ketemu block **{asal.strip()}** di daftar."
        if len(found) > 1:
            names = ", ".join(r["name"] for r in found[:6])
            return False, f"Nama terlalu umum, cocok ke banyak block: {names}. Tulis lebih lengkap."
        row = found[0]
        if not baru.strip():
            for m in row["members"]:
                self.repl.pop(m, None)
            return True, "Penggantian dibatalin."
        new_name = schem.pretty(baru.strip())
        if key_of(new_name) == row["key"]:
            return True, "Nama sama, gak ada yang berubah."
        for m in row["members"]:
            if key_of(m) == key_of(new_name):
                self.repl.pop(m, None)
            else:
                self.repl[m] = new_name
        return True, "OK"

    # ----- tampilan -----
    @staticmethod
    def row_line(r):
        st = stacks.fmt_stacks(r["count"], r["size"])
        extra = f" · {r['count']:,}" if r["size"] > 1 and r["count"] >= r["size"] else ""
        if r["done"]:
            return f"✅ ~~{r['name']} — {st}{extra}~~"
        origin = f" *(dari {', '.join(r['origs'][:3])})*" if r["origs"] else ""
        return f"⬜ **{r['name']}**{origin} — {st}{extra}"

    def build_embed(self):
        rows = self.rows()
        chunk = self.page_rows(rows)
        pages = self.page_count(rows)
        done = sum(1 for r in rows if r["done"])
        slots = sum(math.ceil(r["count"] / r["size"]) for r in rows if not r["done"])
        shulkers = math.ceil(slots / stacks.SHULKER_SLOTS) if slots else 0
        e = discord.Embed(title=f"📦 {self.filename[:200]}",
                          description="\n".join(self.row_line(r) for r in chunk) or "Kosong.",
                          color=COLOR)
        bits = [f"Hal {self.page + 1}/{pages}", f"{done}/{len(rows)} item beres"]
        bits.append(f"sisa {slots} slot (~{shulkers} shulker)" if slots else "semua beres 🎉")
        if self.info:
            bits.append(self.info)
        e.set_footer(text=" • ".join(bits))
        return e


# ---------------------------------------------------------------
# Komponen Discord
# ---------------------------------------------------------------
class SwapModal(discord.ui.Modal, title="Ganti block"):
    asal = discord.ui.TextInput(label="Block yang mau diganti",
                                placeholder="Tulis nama seperti di list, contoh: Stone Bricks",
                                max_length=100)
    baru = discord.ui.TextInput(label="Diganti jadi",
                                placeholder="Contoh: Deepslate Bricks (kosongin = batalin ganti)",
                                required=False, max_length=100)

    def __init__(self, view):
        super().__init__()
        self.stack_view = view

    async def on_submit(self, interaction: discord.Interaction):
        ok, msg = self.stack_view.state.swap(str(self.asal), str(self.baru))
        if not ok:
            await interaction.response.send_message(msg, ephemeral=True)  # cuma kelihatan oleh pengirim
            return
        await self.stack_view.refresh(interaction)


class StackView(discord.ui.View):
    def __init__(self, state: StackState):
        super().__init__(timeout=None)   # persistent: tetap jalan setelah restart
        self.state = state
        self._build()

    def _build(self):
        self.clear_items()
        rows = self.state.rows()
        chunk = self.state.page_rows(rows)
        pages = self.state.page_count(rows)
        if chunk:
            options = [
                discord.SelectOption(
                    label=r["name"][:100], value=r["key"], default=r["done"],
                    description=stacks.fmt_stacks(r["count"], r["size"])[:100])
                for r in chunk
            ]
            sel = discord.ui.Select(custom_id="stk:check", options=options, min_values=0,
                                    max_values=len(options), row=0,
                                    placeholder="Centang block yang udah kekumpul")
            sel.callback = self.on_check
            self.add_item(sel)
        prev = discord.ui.Button(custom_id="stk:prev", emoji="◀", row=1,
                                 style=discord.ButtonStyle.secondary,
                                 disabled=self.state.page <= 0)
        nxt = discord.ui.Button(custom_id="stk:next", emoji="▶", row=1,
                                style=discord.ButtonStyle.secondary,
                                disabled=self.state.page >= pages - 1)
        swap = discord.ui.Button(custom_id="stk:swap", label="Ganti block", emoji="🔁",
                                 row=1, style=discord.ButtonStyle.primary)
        reset = discord.ui.Button(custom_id="stk:reset", label="Reset centang", row=1,
                                  style=discord.ButtonStyle.danger)
        prev.callback, nxt.callback = self.on_prev, self.on_next
        swap.callback, reset.callback = self.on_swap, self.on_reset
        for b in (prev, nxt, swap, reset):
            self.add_item(b)

    async def refresh(self, interaction: discord.Interaction):
        self._build()
        save_state(self.state)
        await interaction.response.edit_message(embed=self.state.build_embed(), view=self)

    async def on_check(self, interaction: discord.Interaction):
        rows = self.state.rows()
        page_keys = [r["key"] for r in self.state.page_rows(rows)]
        self.state.set_page_checks(page_keys, interaction.data.get("values", []))
        await self.refresh(interaction)

    async def on_prev(self, interaction: discord.Interaction):
        self.state.page -= 1
        await self.refresh(interaction)

    async def on_next(self, interaction: discord.Interaction):
        self.state.page += 1
        await self.refresh(interaction)

    async def on_swap(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SwapModal(self))

    async def on_reset(self, interaction: discord.Interaction):
        self.state.reset_checks()
        await self.refresh(interaction)


# ---------------------------------------------------------------
# Dipanggil dari bot.py
# ---------------------------------------------------------------
async def send_stack(interaction: discord.Interaction, filename, info, rows):
    state = StackState(filename, info, rows)
    view = StackView(state)
    msg = await interaction.followup.send(embed=state.build_embed(), view=view, wait=True)
    state.message_id = msg.id
    save_state(state)


def restore_views(client: discord.Client):
    """Pasang lagi tombol/menu buat pesan-pesan lama setelah bot restart."""
    load_registry()
    n = 0
    for mid, d in _registry.items():
        try:
            client.add_view(StackView(StackState.from_dict(d, int(mid))), message_id=int(mid))
            n += 1
        except Exception:
            log.exception("Gagal restore view %s", mid)
    log.info("Restore %d daftar /stack lama", n)
