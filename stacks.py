"""Ubah material list Litematica (hasil 'Write to file') jadi hitungan stack.

Pakai langsung:  python stacks.py material_list.txt [--missing]
Atau lewat bot:  /stacks file:<upload file material list>
"""
import csv
import io
import math
import re
import sys

# ---------------------------------------------------------------
# Ukuran stack. Default 64. Edit kalau ada item yang salah.
# ---------------------------------------------------------------
STACK_16 = ("sign", "banner")                    # akhiran nama (Oak Sign, White Banner)
STACK_16_EXACT = {"ender pearl", "snowball", "egg", "honey bottle", "written book", "bucket"}
STACK_1_ENDS = ("bed", "boat", "raft", "minecart", "saddle", "helmet", "chestplate",
                "leggings", "boots", "sword", "pickaxe", "axe", "shovel", "hoe",
                "elytra", "totem of undying", "potion", "enchanted book")
STACK_1_EXACT = {"cake", "water bucket", "lava bucket", "milk bucket",
                 "powder snow bucket", "shield", "bow", "crossbow", "trident"}
SHULKER_SLOTS = 27
# ---------------------------------------------------------------


def stack_size(name: str) -> int:
    n = name.strip().lower()
    if n in STACK_1_EXACT or n.endswith(STACK_1_ENDS) or n.endswith(" bucket") and n != "bucket":
        return 1
    if n.endswith(STACK_16) or n in STACK_16_EXACT:
        return 16
    return 64


def _num(s: str):
    s = s.strip().replace(",", "").replace(".", "") if re.fullmatch(r"[\d.,]+", s.strip()) else s.strip()
    return int(s) if s.isdigit() else None


def parse_material_list(text: str, column: str = "total", strict: bool = False):
    """Return list of (nama, jumlah). column: 'total' atau 'missing'."""
    rows = []
    idx = {"item": 0, "total": 1, "missing": 2}   # tebakan kalau gak ada header
    seen = {"header": False}

    def handle(cells):
        low = [c.strip().lower() for c in cells]
        if "item" in low and "total" in low:      # baris header
            idx.update({k: low.index(k) for k in ("item", "total", "missing") if k in low})
            seen["header"] = True
            return
        if strict and not seen["header"]:         # mode ketat: wajib ada header Item/Total
            return
        try:
            name = cells[idx["item"]].strip()
            val = _num(cells[idx.get(column, idx["total"])] if idx.get(column, idx["total"]) < len(cells)
                       else cells[idx["total"]])
        except IndexError:
            return
        if name and val is not None:
            rows.append((name, val))

    for raw in text.splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"[+\-=| ]+", line):
            continue
        if "|" in line:
            handle([c for c in line.strip("|").split("|")])
        elif line.count(",") >= 1 and not re.search(r"[:]\s*\d", line):
            for cells in csv.reader(io.StringIO(line)):
                handle(cells)
        elif not strict:
            m = re.match(r"^(.+?)\s*[:x]?\s*(\d[\d,]*)\s*$", line) or None
            if m:
                rows.append((m.group(1).strip(), int(m.group(2).replace(",", ""))))
    return rows


def fmt_stacks(count: int, size: int) -> str:
    if size == 1:
        return f"{count} (gak bisa di-stack)"
    full, rest = divmod(count, size)
    unit = "stack" if size == 64 else f"stack({size})"
    if full == 0:
        return f"{rest}"
    if rest == 0:
        return f"{full} {unit}"
    return f"{full} {unit} + {rest}"


def convert(rows):
    """Return (baris_teks, total_slot, jumlah_shulker)."""
    lines, slots = [], 0
    for name, count in rows:
        if count <= 0:
            continue
        size = stack_size(name)
        slots += math.ceil(count / size)
        lines.append(f"{name}: {count:,} = {fmt_stacks(count, size)}")
    return lines, slots, math.ceil(slots / SHULKER_SLOTS) if slots else 0


def render(rows) -> str:
    lines, slots, shulkers = convert(rows)
    lines.append("")
    lines.append(f"Total {len(lines) - 1} jenis item | {slots} slot | ~{shulkers} shulker box ({SHULKER_SLOTS} slot)")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Pakai: python stacks.py file.txt [--missing]")
    col = "missing" if "--missing" in sys.argv else "total"
    data = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    rows = parse_material_list(data, col)
    print(render(rows) if rows else "Gak ada item yang kebaca dari file itu.")
