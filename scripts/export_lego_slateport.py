#!/usr/bin/env python3
"""Export the Slateport Upon Bailton 64x64 zone into packed LEGO brick JSON."""

from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import amulet.nbt as nbt
import leveldb
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO_ROOT / "data" / "work_copy" / "l6AhtWY9pQw=" / "db"
DEFAULT_OUT = REPO_ROOT / "viewer" / "public" / "slateport_lego.json"

# Slateport Upon Bailton 64x64 hotspot from cluster_summary.json
X_MIN, X_MAX = -162, -99
Z_MIN, Z_MAX = 83, 146
SIZE_X = X_MAX - X_MIN + 1  # 64
SIZE_Z = Z_MAX - Z_MIN + 1  # 64

TAG_SUBCHUNK = 47  # 0x2F

SKIP_BLOCKS = {
    "air",
    "cave_air",
    "void_air",
    "structure_void",
    "light_block",
    "barrier",
}

# Authentic-ish LEGO color hexes + names
LEGO_COLORS = {
    "white": ("#F4F4F4", "White"),
    "light_bluish_gray": ("#A0A5A9", "Light Bluish Gray"),
    "dark_bluish_gray": ("#6C6E68", "Dark Bluish Gray"),
    "black": ("#1B2A34", "Black"),
    "tan": ("#E4CD9E", "Tan"),
    "dark_tan": ("#958A73", "Dark Tan"),
    "reddish_brown": ("#582A12", "Reddish Brown"),
    "dark_brown": ("#352100", "Dark Brown"),
    "nougat": ("#D09168", "Medium Nougat"),
    "bright_green": ("#4B9F4A", "Bright Green"),
    "dark_green": ("#184632", "Dark Green"),
    "sand_green": ("#A0BCAC", "Sand Green"),
    "olive_green": ("#9B9A5A", "Olive Green"),
    "bright_blue": ("#0055BF", "Bright Blue"),
    "medium_azure": ("#36AEBF", "Medium Azure"),
    "dark_blue": ("#0A3463", "Dark Blue"),
    "bright_red": ("#C91A09", "Bright Red"),
    "dark_red": ("#720E0F", "Dark Red"),
    "orange": ("#FE8A18", "Orange"),
    "yellow": ("#F2CD37", "Yellow"),
    "gold": ("#B48455", "Pearl Gold"),
    "purple": ("#81007B", "Dark Purple"),
    "magenta": ("#923978", "Magenta"),
    "pink": ("#FC97AC", "Bright Pink"),
    "lime": ("#BBE90B", "Lime"),
    "copper": ("#B46A00", "Copper"),
    "trans_clear": ("#D8EEFF", "Trans-Clear"),
    "trans_blue": ("#2C9CE6", "Trans-Light Blue"),
    "trans_yellow": ("#F5CD2F", "Trans-Yellow"),
    "trans_orange": ("#F08F1C", "Trans-Orange"),
}

# Standard LEGO brick footprints in packing priority order (even Y / odd Y)
FOOTPRINTS_EVEN = [(4, 2), (2, 4), (2, 2), (4, 1), (1, 4), (2, 1), (1, 2), (1, 1)]
FOOTPRINTS_ODD = [(2, 4), (4, 2), (2, 2), (1, 4), (4, 1), (1, 2), (2, 1), (1, 1)]

# Clearly player-built substrings used only to auto-detect the main diorama Y floor
BUILT_DETECT_TOKENS = (
    "planks",
    "concrete",
    "polished_",
    "glass",
    "brick",
    "slab",
    "stairs",
    "fence",
    "door",
    "wool",
    "carpet",
    "chest",
    "sign",
    "lantern",
    "shelf",
    "bookshelf",
)


def is_player_built(short: str) -> bool:
    return any(tok in short for tok in BUILT_DETECT_TOKENS)


def nbt_str(tag: Any) -> str:
    if tag is None:
        return ""
    if hasattr(tag, "py_str"):
        return tag.py_str
    return str(tag)


def parse_subchunk_layer0(data: bytes) -> tuple[list[str], np.ndarray | None] | None:
    """
    Parse Bedrock subchunk (0x2F) storage layer 0.
    Supports versions 1, 8, 9, and 10 (v10 shares the v9 header layout).
    """
    if not data:
        return None
    version = data[0]
    if version == 1:
        storage_count = 1
        offset = 1
    elif version == 8:
        if len(data) < 2:
            return None
        storage_count = data[1]
        offset = 2
    elif version in (9, 10):
        if len(data) < 3:
            return None
        storage_count = data[1]
        offset = 3
    else:
        return None

    if storage_count <= 0 or offset >= len(data):
        return None

    palette_header = data[offset]
    offset += 1
    if palette_header & 1:
        return None  # runtime IDs not used on disk

    bits_per_block = palette_header >> 1
    if bits_per_block == 0:
        ro = nbt.ReadOffset()
        try:
            named = nbt.read_nbt(data[offset:], preset=nbt.bedrock_encoding, read_offset=ro)
        except Exception:
            return None
        name = nbt_str(named.tag["name"]) if "name" in named.tag else ""
        return ([name], None)

    blocks_per_word = 32 // bits_per_block
    word_count = (4096 + blocks_per_word - 1) // blocks_per_word
    word_bytes = word_count * 4
    if offset + word_bytes + 4 > len(data):
        return None

    words_slice = data[offset : offset + word_bytes]
    offset += word_bytes

    palette_len = struct.unpack_from("<I", data, offset)[0]
    offset += 4

    palette_names: list[str] = []
    for _ in range(palette_len):
        ro = nbt.ReadOffset()
        try:
            named = nbt.read_nbt(data[offset:], preset=nbt.bedrock_encoding, read_offset=ro)
        except Exception:
            return None
        if ro.offset <= 0:
            return None
        offset += ro.offset
        name = nbt_str(named.tag["name"]) if "name" in named.tag else ""
        palette_names.append(name)

    words = np.frombuffer(words_slice, dtype="<u4")
    mask = (1 << bits_per_block) - 1
    shifts = np.arange(blocks_per_word, dtype=np.uint32) * bits_per_block
    indices = ((words[:, None] >> shifts[None, :]) & mask).reshape(-1)[:4096].astype(np.uint16)
    return (palette_names, indices)


def map_block_to_lego(full_name: str) -> tuple[str, str, str, float, bool] | None:
    """
    Map a Minecraft block name to:
      (color_hex, color_name, part_type, height, is_opaque)
    Returns None for air / non-renderable blocks.
    """
    short = full_name.split(":", 1)[-1]
    if short in SKIP_BLOCKS:
        return None

    # Determine part shape & height
    part_type = "brick"
    height = 1.0
    is_opaque = True

    if "water" in short:
        color_hex, color_name = LEGO_COLORS["trans_blue"]
        return (color_hex, color_name, "trans_brick", 0.9, False)
    if "lava" in short:
        color_hex, color_name = LEGO_COLORS["trans_orange"]
        return (color_hex, color_name, "trans_brick", 0.9, False)
    if "glass" in short or short == "ice" or short == "packed_ice" or short == "blue_ice":
        if "blue" in short or "cyan" in short or "ice" in short:
            color_hex, color_name = LEGO_COLORS["trans_blue"]
        elif "yellow" in short or "orange" in short:
            color_hex, color_name = LEGO_COLORS["trans_yellow"]
        else:
            color_hex, color_name = LEGO_COLORS["trans_clear"]
        return (color_hex, color_name, "trans_brick", 1.0, False)
    if "lantern" in short or "glowstone" in short or "torch" in short or "candle" in short or "beacon" in short:
        color_hex, color_name = LEGO_COLORS["trans_yellow"]
        h = 0.65 if ("torch" in short or "candle" in short or "lantern" in short) else 1.0
        return (color_hex, color_name, "trans_brick", h, False)

    if "carpet" in short or "pressure_plate" in short or "rail" in short or "snow_layer" in short:
        part_type = "tile"
        height = 0.25
        is_opaque = False
    elif "slab" in short or "trapdoor" in short or "bed" in short or "daylight" in short:
        part_type = "plate"
        height = 0.5
        is_opaque = False
    elif "stairs" in short:
        part_type = "plate"
        height = 0.75
        is_opaque = False
    elif "fence" in short or "wall" in short or "bars" in short or "chain" in short or "door" in short or "sign" in short or "banner" in short or "flower" in short or "fern" in short or "tallgrass" in short or "short_grass" in short or "sapling" in short or "ladder" in short:
        part_type = "brick"
        height = 0.85
        is_opaque = False

    # Color mapping
    c_key = "light_bluish_gray"
    if "white" in short or "quartz" in short or "calcite" in short or "diorite" in short or "snow" in short or "birch" in short or "bone" in short:
        c_key = "white"
    elif "black" in short or "obsidian" in short or "coal" in short or "basalt" in short or "netherite" in short:
        c_key = "black"
    elif "deepslate" in short or "tuff" in short or "anvil" in short or "cauldron" in short or "hopper" in short or "dark_gray" in short or "gray" in short:
        c_key = "dark_bluish_gray"
    elif "dark_oak" in short or "spruce" in short or "mud" in short or "soul" in short:
        c_key = "dark_brown"
    elif "oak" in short or "wood" in short or "planks" in short or "log" in short or "chest" in short or "barrel" in short or "bookshelf" in short or "shelf" in short or "lectern" in short or "crafting" in short or "dirt" in short or "farmland" in short or "composter" in short or "sign" in short or "ladder" in short:
        c_key = "reddish_brown"
    elif "jungle" in short or "acacia" in short or "mangrove" in short or "terracotta" in short or "brick" in short:
        c_key = "nougat" if "jungle" in short else ("dark_red" if "brick" in short or "mangrove" in short else "orange")
    elif "cherry" in short or "pink" in short:
        c_key = "pink"
    elif "sand" in short or "bamboo" in short or "hay" in short or "path" in short or "end_stone" in short:
        c_key = "tan"
    elif "grass" in short or "moss" in short or "lime" in short:
        c_key = "bright_green"
    elif "leaves" in short or "vine" in short or "azalea" in short or "fern" in short or "cactus" in short or "green" in short or "emerald" in short:
        c_key = "dark_green"
    elif "copper" in short:
        c_key = "sand_green" if ("oxidized" in short or "weathered" in short) else "copper"
    elif "prismarine" in short or "warped" in short or "cyan" in short or "light_blue" in short:
        c_key = "medium_azure"
    elif "blue" in short or "lapis" in short:
        c_key = "bright_blue"
    elif "red" in short or "crimson" in short or "tnt" in short or "nether" in short:
        c_key = "bright_red"
    elif "orange" in short or "pumpkin" in short:
        c_key = "orange"
    elif "yellow" in short or "gold" in short or "sponge" in short or "bee" in short or "honey" in short:
        c_key = "yellow"
    elif "purple" in short or "amethyst" in short or "purpur" in short or "shulker" in short:
        c_key = "purple"
    elif "magenta" in short:
        c_key = "magenta"
    elif "stone" in short or "andesite" in short or "cobble" in short or "gravel" in short or "iron" in short or "furnace" in short or "smoker" in short or "clay" in short:
        c_key = "light_bluish_gray"
    elif "granite" in short:
        c_key = "nougat"

    color_hex, color_name = LEGO_COLORS[c_key]
    return (color_hex, color_name, part_type, height, is_opaque)


def extract_voxels(db_path: Path) -> tuple[dict[tuple[int, int, int], str], dict[int, int]]:
    """Extract all non-air blocks inside X[-162..-99], Z[83..146] across all subchunks."""
    cx_min, cx_max = X_MIN // 16, X_MAX // 16
    cz_min, cz_max = Z_MIN // 16, Z_MAX // 16

    voxels: dict[tuple[int, int, int], str] = {}
    built_per_y: Counter[int] = Counter()

    db = leveldb.LevelDB(str(db_path))
    try:
        for cx in range(cx_min, cx_max + 1):
            for cz in range(cz_min, cz_max + 1):
                wx0, wz0 = cx * 16, cz * 16
                # Overlap bounds within this chunk
                lx_start = max(0, X_MIN - wx0)
                lx_end = min(15, X_MAX - wx0)
                lz_start = max(0, Z_MIN - wz0)
                lz_end = min(15, Z_MAX - wz0)

                for sub_y in range(-4, 20):
                    key = struct.pack("<iiBb", cx, cz, TAG_SUBCHUNK, sub_y)
                    try:
                        raw = db.get(key)
                    except KeyError:
                        continue
                    if not raw:
                        continue
                    parsed = parse_subchunk_layer0(raw)
                    if parsed is None:
                        continue
                    palette_names, indices = parsed
                    shorts = [n.split(":", 1)[-1] for n in palette_names]
                    non_skip = [s not in SKIP_BLOCKS for s in shorts]
                    if not any(non_skip):
                        continue

                    wy0 = sub_y * 16
                    if indices is None:
                        short = shorts[0]
                        is_built = is_player_built(short)
                        for lx in range(lx_start, lx_end + 1):
                            wx = wx0 + lx
                            for lz in range(lz_start, lz_end + 1):
                                wz = wz0 + lz
                                for ly in range(16):
                                    wy = wy0 + ly
                                    voxels[(wx, wy, wz)] = short
                                    if is_built:
                                        built_per_y[wy] += 1
                    else:
                        grid = indices.reshape(16, 16, 16)
                        sub = grid[lx_start : lx_end + 1, lz_start : lz_end + 1, :]
                        nz_lx, nz_lz, nz_ly = np.nonzero(
                            np.isin(sub, [i for i, ok in enumerate(non_skip) if ok])
                        )
                        for dlx, dlz, ly in zip(nz_lx.tolist(), nz_lz.tolist(), nz_ly.tolist()):
                            pid = int(sub[dlx, dlz, ly])
                            short = shorts[pid]
                            wx = wx0 + lx_start + dlx
                            wz = wz0 + lz_start + dlz
                            wy = wy0 + ly
                            voxels[(wx, wy, wz)] = short
                            if is_player_built(short):
                                built_per_y[wy] += 1
    finally:
        db.close()

    return voxels, dict(built_per_y)


def detect_y_bounds(
    voxels: dict[tuple[int, int, int], str], built_per_y: dict[int, int]
) -> tuple[int, int]:
    """Choose a clean diorama Y range around the main built structure + terrain base."""
    all_ys = [y for (_x, y, _z) in voxels]
    if not all_ys:
        return (60, 80)

    # Find lowest Y with meaningful player-built presence (>= 40 built blocks)
    significant_built_ys = [y for y, cnt in built_per_y.items() if cnt >= 40]
    if significant_built_ys:
        min_y = min(significant_built_ys) - 3  # 3-block diorama baseplate
    else:
        min_y = 60
    max_y = max(all_ys)
    return (min_y, max_y)


def pack_lego_bricks(
    voxels: dict[tuple[int, int, int], str], min_y: int, max_y: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Cull hidden voxels and pack visible ones into LEGO brick instances per Y layer."""
    size_y = max_y - min_y + 1

    # Pre-map voxels in [min_y..max_y]
    mapped: dict[tuple[int, int, int], tuple[str, str, str, float, bool, str]] = {}
    opaque_grid = np.zeros((SIZE_X, size_y, SIZE_Z), dtype=bool)

    for (wx, wy, wz), short in voxels.items():
        if wy < min_y or wy > max_y:
            continue
        info = map_block_to_lego(short)
        if info is None:
            continue
        color_hex, color_name, part_type, height, is_opaque = info
        lx, ly, lz = wx - X_MIN, wy - min_y, wz - Z_MIN
        mapped[(lx, ly, lz)] = (color_hex, color_name, part_type, height, is_opaque, short)
        if is_opaque:
            opaque_grid[lx, ly, lz] = True

    raw_voxel_count = len(mapped)

    # Cull interior voxels completely surrounded by opaque neighbors on all 6 faces
    # (keep boundary faces of the 64x64 diorama visible for clean cutaway edges)
    visible_by_y: dict[int, dict[tuple[int, int], tuple[str, str, str, float, bool, bool, str]]] = {
        ly: {} for ly in range(size_y)
    }
    visible_count = 0

    for (lx, ly, lz), (color_hex, color_name, part_type, height, is_opaque, short) in mapped.items():
        if is_opaque and 0 < lx < SIZE_X - 1 and 0 < ly < size_y - 1 and 0 < lz < SIZE_Z - 1:
            if (
                opaque_grid[lx - 1, ly, lz]
                and opaque_grid[lx + 1, ly, lz]
                and opaque_grid[lx, ly - 1, lz]
                and opaque_grid[lx, ly + 1, lz]
                and opaque_grid[lx, ly, lz - 1]
                and opaque_grid[lx, ly, lz + 1]
            ):
                continue

        above_opaque = (ly + 1 < size_y) and bool(opaque_grid[lx, ly + 1, lz])
        has_studs = (part_type != "tile") and (not above_opaque)
        visible_by_y[ly][(lx, lz)] = (
            color_hex,
            color_name,
            part_type,
            height,
            has_studs,
            is_opaque,
            short,
        )
        visible_count += 1

    # Greedy 2D packing per Y layer (sorted bottom-to-top for O(1) layer slider in viewer)
    bricks: list[dict[str, Any]] = []
    part_counts: Counter[str] = Counter()
    color_counts: Counter[str] = Counter()

    for ly in range(size_y):
        layer = visible_by_y[ly]
        if not layer:
            continue
        used: set[tuple[int, int]] = set()
        footprints = FOOTPRINTS_EVEN if (ly % 2 == 0) else FOOTPRINTS_ODD

        for lz in range(SIZE_Z):
            for lx in range(SIZE_X):
                if (lx, lz) in used or (lx, lz) not in layer:
                    continue
                color_hex, color_name, part_type, height, has_studs, is_opaque, short = layer[
                    (lx, lz)
                ]
                sig = (color_hex, part_type, height, has_studs)

                chosen_w, chosen_d = 1, 1
                for fw, fd in footprints:
                    if lx + fw > SIZE_X or lz + fd > SIZE_Z:
                        continue
                    ok = True
                    for dx in range(fw):
                        for dz in range(fd):
                            pos = (lx + dx, lz + dz)
                            if pos in used or pos not in layer:
                                ok = False
                                break
                            c2, _cn2, p2, h2, hs2, _op2, _s2 = layer[pos]
                            if (c2, p2, h2, hs2) != sig:
                                ok = False
                                break
                        if not ok:
                            break
                    if ok:
                        chosen_w, chosen_d = fw, fd
                        break

                for dx in range(chosen_w):
                    for dz in range(chosen_d):
                        used.add((lx + dx, lz + dz))

                label_dim = f"{min(chosen_w, chosen_d)}x{max(chosen_w, chosen_d)}"
                part_label = f"{label_dim} {part_type}"
                part_counts[part_label] += 1
                color_counts[color_name] += 1

                bricks.append(
                    {
                        "x": lx,
                        "y": ly,
                        "z": lz,
                        "w": chosen_w,
                        "d": chosen_d,
                        "h": height,
                        "colorHex": color_hex,
                        "colorName": color_name,
                        "partType": part_type,
                        "hasStuds": has_studs,
                        "block": short,
                    }
                )

    stats = {
        "rawVoxels": raw_voxel_count,
        "visibleVoxels": visible_count,
        "culledVoxels": raw_voxel_count - visible_count,
        "brickCount": len(bricks),
        "packingRatio": round(visible_count / len(bricks), 2) if bricks else 0.0,
        "topParts": dict(part_counts.most_common(10)),
        "topColors": dict(color_counts.most_common(10)),
    }
    return bricks, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Export Slateport 64x64 zone to LEGO brick JSON.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to Bedrock LevelDB db/")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output JSON path")
    parser.add_argument("--min-y", type=int, default=None, help="Minimum world Y to include")
    parser.add_argument("--max-y", type=int, default=None, help="Maximum world Y to include")
    args = parser.parse_args()

    voxels, built_per_y = extract_voxels(args.db)
    auto_min_y, auto_max_y = detect_y_bounds(voxels, built_per_y)
    min_y = args.min_y if args.min_y is not None else auto_min_y
    max_y = args.max_y if args.max_y is not None else auto_max_y

    bricks, stats = pack_lego_bricks(voxels, min_y, max_y)

    payload = {
        "meta": {
            "name": "Slateport Upon Bailton",
            "origin": {"x": X_MIN, "y": min_y, "z": Z_MIN},
            "worldBounds": {
                "xMin": X_MIN,
                "xMax": X_MAX,
                "yMin": min_y,
                "yMax": max_y,
                "zMin": Z_MIN,
                "zMax": Z_MAX,
            },
            "size": {
                "x": SIZE_X,
                "y": max_y - min_y + 1,
                "z": SIZE_Z,
            },
            "stats": stats,
        },
        "bricks": bricks,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    size_mb = args.out.stat().st_size / (1024 * 1024)

    print("=== Slateport LEGO Export Summary ===")
    print(f"World bounds:    X[{X_MIN}..{X_MAX}] Y[{min_y}..{max_y}] Z[{Z_MIN}..{Z_MAX}]")
    print(f"Grid size:       {SIZE_X} x {max_y - min_y + 1} x {SIZE_Z}")
    print(f"Raw voxels:      {stats['rawVoxels']:,}")
    print(f"Culled hidden:   {stats['culledVoxels']:,}")
    print(f"Visible voxels:  {stats['visibleVoxels']:,}")
    print(f"Packed bricks:   {stats['brickCount']:,} ({stats['packingRatio']}x packing)")
    print(f"Output file:     {args.out} ({size_mb:.2f} MB)")
    print("Top parts:       " + ", ".join(f"{k}:{v:,}" for k, v in list(stats["topParts"].items())[:6]))
    print("Top colors:      " + ", ".join(f"{k}:{v:,}" for k, v in list(stats["topColors"].items())[:6]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
