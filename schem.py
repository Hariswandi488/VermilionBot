"""Baca file schematic (.litematic, .schem, .nbt) dan hitung material-nya.

Gak butuh library tambahan (NBT reader-nya ditulis sendiri).
"""
import gzip
import re
import struct
from collections import Counter


class SchemError(ValueError):
    pass


# ---------------------------------------------------------------
# NBT reader minimal
# ---------------------------------------------------------------
def parse_nbt(data: bytes):
    try:
        data = gzip.decompress(data)
    except OSError:
        pass  # mungkin gak dikompres
    buf = memoryview(data)
    pos = [0]

    def take(n):
        p = pos[0]
        pos[0] = p + n
        if pos[0] > len(buf):
            raise SchemError("File rusak atau terpotong.")
        return buf[p:pos[0]]

    def rd(fmt):
        return struct.unpack(fmt, take(struct.calcsize(fmt)))[0]

    def rstr():
        return bytes(take(rd(">H"))).decode("utf-8", "replace")

    def payload(t):
        if t == 1: return rd(">b")
        if t == 2: return rd(">h")
        if t == 3: return rd(">i")
        if t == 4: return rd(">q")
        if t == 5: return rd(">f")
        if t == 6: return rd(">d")
        if t == 7: return bytes(take(rd(">i")))
        if t == 8: return rstr()
        if t == 9:
            et, n = rd(">b"), rd(">i")
            return [payload(et) for _ in range(n)]
        if t == 10:
            d = {}
            while True:
                tt = rd(">b")
                if tt == 0:
                    return d
                name = rstr()
                d[name] = payload(tt)
        if t == 11:
            n = rd(">i")
            return list(struct.unpack(f">{n}i", take(4 * n)))
        if t == 12:
            n = rd(">i")
            return list(struct.unpack(f">{n}q", take(8 * n)))
        raise SchemError("Bukan file NBT yang valid.")

    if rd(">b") != 10:
        raise SchemError("Bukan file schematic yang valid.")
    rstr()
    return payload(10)


# ---------------------------------------------------------------
# Block -> item
# ---------------------------------------------------------------
SKIP = {"air", "cave_air", "void_air", "water", "lava", "bubble_column", "fire",
        "soul_fire", "nether_portal", "end_portal", "end_gateway",
        "moving_piston", "piston_head"}

RENAME = {
    "redstone_wire": "redstone", "tripwire": "string", "carrots": "carrot",
    "potatoes": "potato", "beetroots": "beetroot_seeds", "wheat": "wheat_seeds",
    "melon_stem": "melon_seeds", "pumpkin_stem": "pumpkin_seeds",
    "attached_melon_stem": "melon_seeds", "attached_pumpkin_stem": "pumpkin_seeds",
    "sweet_berry_bush": "sweet_berries", "cocoa": "cocoa_beans",
    "kelp_plant": "kelp", "bamboo_sapling": "bamboo",
    "water_cauldron": "cauldron", "lava_cauldron": "cauldron",
    "powder_snow_cauldron": "cauldron", "frosted_ice": "ice", "farmland": "dirt",
    "twisting_vines_plant": "twisting_vines", "weeping_vines_plant": "weeping_vines",
    "cave_vines": "glow_berries", "cave_vines_plant": "glow_berries",
    "big_dripleaf_stem": "big_dripleaf", "tall_seagrass": "seagrass",
    "torchflower_crop": "torchflower_seeds", "pitcher_crop": "pitcher_pod",
}
TALL = {"tall_grass", "large_fern", "sunflower", "lilac", "rose_bush", "peony",
        "tall_seagrass", "pitcher_plant", "small_dripleaf"}
WALL_SUFFIXES = ("_wall_sign", "_wall_hanging_sign", "_wall_banner",
                 "_wall_head", "_wall_skull")


def block_to_items(name: str, props: dict):
    """Return list of (item_id, jumlah) buat satu blok."""
    name = name.split(":", 1)[-1]
    if name in SKIP:
        return []
    if name.startswith("potted_"):
        plant = name[7:]
        return [("flower_pot", 1), (RENAME.get(plant, plant), 1)]
    if name.endswith("candle_cake"):
        return [("cake", 1), (name[: -len("_cake")], 1)]
    if "wall_torch" in name:
        name = name.replace("wall_torch", "torch")
    elif name.endswith(WALL_SUFFIXES):
        name = name.replace("_wall_", "_")
    if (name.endswith("_door") or name in TALL) and props.get("half") == "upper":
        return []
    if name.endswith("_bed") and props.get("part") == "head":
        return []
    n = 1
    try:
        if name.endswith("slab") and props.get("type") == "double":
            n = 2
        elif name == "snow":
            n = int(props.get("layers", 1))
        elif name == "candle" or name.endswith("_candle"):
            n = int(props.get("candles", 1))
        elif name == "sea_pickle":
            n = int(props.get("pickles", 1))
        elif name == "turtle_egg":
            n = int(props.get("eggs", 1))
    except ValueError:
        n = 1
    return [(RENAME.get(name, name), n)]


def pretty(item: str) -> str:
    return item.replace("_", " ").title().replace("Tnt", "TNT")


def split_state(s: str):
    m = re.match(r"^([^\[]+)(?:\[(.*)\])?$", s)
    props = {}
    if m.group(2):
        for kv in m.group(2).split(","):
            k, _, v = kv.partition("=")
            props[k] = v
    return m.group(1), props


# ---------------------------------------------------------------
# Format readers
# ---------------------------------------------------------------
def count_packed(longs, bits, volume, palette_len):
    """Hitung berapa kali tiap index palette muncul (format bit-packed Litematica)."""
    mask = (1 << bits) - 1
    counts = [0] * palette_len
    n = len(longs)
    try:
        for i in range(volume):
            sb = i * bits
            sl = sb >> 6
            sh = sb & 63
            v = longs[sl] >> sh
            if sh + bits > 64:
                v |= longs[sl + 1] << (64 - sh)
            counts[v & mask] += 1
    except IndexError:
        raise SchemError("Data blok di file rusak (ukuran gak cocok).")
    return counts


def _add(counter, name, props, times):
    for item, n in block_to_items(name, props):
        counter[item] += n * times


def read_litematic(root):
    counter = Counter()
    for region in root["Regions"].values():
        pal = region["BlockStatePalette"]
        size = region["Size"]
        volume = abs(size["x"] * size["y"] * size["z"])
        longs = [v & 0xFFFFFFFFFFFFFFFF for v in region["BlockStates"]]
        bits = max(2, (len(pal) - 1).bit_length())
        for i, c in enumerate(count_packed(longs, bits, volume, len(pal))):
            if c:
                _add(counter, pal[i]["Name"], pal[i].get("Properties", {}), c)
    enc = root.get("Metadata", {}).get("EnclosingSize")
    info = f"{enc['x']} x {enc['y']} x {enc['z']}" if enc else ""
    return counter, info


def read_sponge(root):
    root = root.get("Schematic", root)
    blocks = root.get("Blocks")
    if isinstance(blocks, dict) and "Palette" in blocks:
        pal, data = blocks["Palette"], blocks["Data"]
    else:
        pal, data = root["Palette"], root["BlockData"]
    inv = {v: k for k, v in pal.items()}
    idx = Counter()
    i, n = 0, len(data)
    while i < n:
        v = shift = 0
        while True:
            b = data[i]
            i += 1
            v |= (b & 0x7F) << shift
            if not b & 0x80:
                break
            shift += 7
        idx[v] += 1
    counter = Counter()
    for k, c in idx.items():
        name, props = split_state(inv.get(k, "minecraft:air"))
        _add(counter, name, props, c)
    info = ""
    if "Width" in root:
        info = f"{root['Width']} x {root['Height']} x {root['Length']}"
    return counter, info


def read_structure(root):
    pal = root["palette"] if "palette" in root else root["palettes"][0]
    idx = Counter(b["state"] for b in root["blocks"])
    counter = Counter()
    for k, c in idx.items():
        _add(counter, pal[k]["Name"], pal[k].get("Properties", {}), c)
    s = root.get("size")
    return counter, (f"{s[0]} x {s[1]} x {s[2]}" if s else "")


def read_schematic(data: bytes):
    """Return (rows, info). rows = [(nama item, jumlah)] urut dari terbanyak."""
    root = parse_nbt(data)
    try:
        if "Regions" in root:
            counter, info = read_litematic(root)
        elif "Schematic" in root or "BlockData" in root:
            counter, info = read_sponge(root)
        elif ("palette" in root or "palettes" in root) and "blocks" in root:
            counter, info = read_structure(root)
        elif "Blocks" in root and "Materials" in root:
            raise SchemError(
                "Format .schematic lama (MCEdit) gak didukung. "
                "Buka di Litematica/WorldEdit lalu simpan ulang jadi .litematic atau .schem."
            )
        else:
            raise SchemError("Format schematic gak dikenali.")
    except (KeyError, TypeError, AttributeError):
        raise SchemError("Struktur file gak sesuai format yang didukung.")
    rows = [(pretty(k), v) for k, v in counter.most_common() if v > 0]
    return rows, info
