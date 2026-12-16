#!/usr/bin/env python3
"""Scoped inspection of specific Overworld clusters (subchunks 0x2F + BlockEntities 0x31)."""

from __future__ import annotations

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
WORK_COPY = REPO_ROOT / "data" / "work_copy"
OUTPUT_JSON = REPO_ROOT / "data" / "cluster_summary.json"

TAG_SUBCHUNK = 47       # 0x2F
TAG_BLOCK_ENTITY = 49   # 0x31

# Target clusters from Step 1 (inclusive world block bounds)
CLUSTERS = [
    {
        "id": 1,
        "name": "Cluster #1",
        "x_min": 5120,
        "x_max": 5375,
        "z_min": 0,
        "z_max": 255,
    },
    {
        "id": 2,
        "name": "Cluster #2",
        "x_min": -256,
        "x_max": -1,
        "z_min": 0,
        "z_max": 255,
    },
]

WINDOW_SIZE = 64
BLOCK_ENTITY_WEIGHT = 25

# Substrings / suffixes identifying non-natural / player-built blocks in Bedrock block IDs.
BUILT_SUBSTRINGS = (
    "planks",
    "stripped_",
    "_slab",
    "_stairs",
    "_fence",
    "_wall",
    "_door",
    "_trapdoor",
    "_button",
    "_pressure_plate",
    "stonebrick",
    "stone_brick",
    "deepslate_brick",
    "deepslate_tile",
    "polished_",
    "chiseled_",
    "smooth_stone",
    "brick_block",
    "nether_brick",
    "mud_brick",
    "quartz_block",
    "purpur",
    "prismarine_brick",
    "cut_copper",
    "copper_grate",
    "copper_bulb",
    "concrete",
    "glazed_terracotta",
    "wool",
    "carpet",
    "glass",
    "iron_bars",
    "chain",
    "chest",
    "barrel",
    "shulker_box",
    "crafting_table",
    "furnace",
    "smoker",
    "anvil",
    "enchanting_table",
    "brewing_stand",
    "grindstone",
    "smithing_table",
    "stonecutter",
    "cartography_table",
    "fletching_table",
    "loom",
    "lectern",
    "composter",
    "cauldron",
    "beacon",
    "conduit",
    "bookshelf",
    "bed",
    "bell",
    "respawn_anchor",
    "lodestone",
    "jukebox",
    "noteblock",
    "torch",
    "lantern",
    "glowstone",
    "redstone_lamp",
    "end_rod",
    "candle",
    "campfire",
    "sign",
    "banner",
    "frame",
    "flower_pot",
    "decorated_pot",
    "scaffolding",
    "ladder",
    "rail",
    "piston",
    "observer",
    "redstone_wire",
    "repeater",
    "comparator",
    "hopper",
    "dropper",
    "dispenser",
    "crafter",
    "lever",
    "daylight_detector",
    "target",
    "tnt",
    "farmland",
    "grass_path",
    "hay_block",
    "cobblestone",
)

EXCLUDED_BLOCKS = {
    "minecraft:air",
    "minecraft:cave_air",
    "minecraft:void_air",
    "minecraft:water",
    "minecraft:flowing_water",
    "minecraft:lava",
    "minecraft:flowing_lava",
    "minecraft:bedrock",
    "minecraft:monster_egg",
}

NATURAL_PREFIXES = (
    "minecraft:infested_",
)


def is_built_block(name: str) -> bool:
    if name in EXCLUDED_BLOCKS:
        return False
    if name.startswith(NATURAL_PREFIXES):
        return False
    short = name.split(":", 1)[-1]
    if short == "bedrock":
        return False
    return any(tok in short for tok in BUILT_SUBSTRINGS)


def find_world_root(base_dir: Path) -> Path:
    if (base_dir / "level.dat").is_file() and (base_dir / "db").is_dir():
        return base_dir
    for level_dat in base_dir.rglob("level.dat"):
        if (level_dat.parent / "db").is_dir():
            return level_dat.parent
    raise FileNotFoundError(f"Could not locate world root under {base_dir}")


def nbt_str(tag: Any) -> str:
    if tag is None:
        return ""
    if hasattr(tag, "py_str"):
        return tag.py_str
    return str(tag)


def nbt_int(tag: Any, default: int = 0) -> int:
    if tag is None:
        return default
    if hasattr(tag, "py_int"):
        return tag.py_int
    try:
        return int(tag)
    except (TypeError, ValueError):
        return default


def read_nbt_stream(data: bytes) -> list[nbt.CompoundTag]:
    """Parse concatenated little-endian uncompressed Bedrock NBT compounds."""
    tags: list[nbt.CompoundTag] = []
    offset = 0
    total = len(data)
    while offset < total:
        ro = nbt.ReadOffset()
        try:
            named = nbt.read_nbt(data[offset:], preset=nbt.bedrock_encoding, read_offset=ro)
        except Exception:
            break
        if ro.offset <= 0:
            break
        offset += ro.offset
        if isinstance(named.tag, nbt.CompoundTag):
            tags.append(named.tag)
    return tags


def parse_subchunk_layer0(data: bytes) -> tuple[list[str], np.ndarray | None] | None:
    """
    Parse Bedrock subchunk (0x2F) storage layer 0.
    Supports versions 1, 8, 9, and 10 (v10 uses v9 header: version, storage_count, subchunk_y).
    Returns (palette_names, block_indices_4096_or_None_if_uniform_0).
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
        # data[2] is signed int8 subchunk_y
        offset = 3
    else:
        return None

    if storage_count <= 0 or offset >= len(data):
        return None

    # Parse layer 0 only
    palette_header = data[offset]
    offset += 1
    is_runtime = palette_header & 1
    if is_runtime:
        # Runtime IDs are network-only, not persistent disk saves
        return None

    bits_per_block = palette_header >> 1
    if bits_per_block == 0:
        # Single-block uniform subchunk: 0 words, 1 NBT compound immediately follows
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

    # Fast skip: if no palette entry is a built block, don't unpack the 4096 indices
    if not any(is_built_block(n) for n in palette_names):
        return (palette_names, np.empty(0, dtype=np.uint16))

    words = np.frombuffer(words_slice, dtype="<u4")
    mask = (1 << bits_per_block) - 1
    shifts = np.arange(blocks_per_word, dtype=np.uint32) * bits_per_block
    # Broadcast: (word_count, 1) >> (1, blocks_per_word) -> flatten[:4096]
    indices = ((words[:, None] >> shifts[None, :]) & mask).reshape(-1)[:4096].astype(np.uint16)
    return (palette_names, indices)


def extract_sign_texts(be: nbt.CompoundTag) -> list[dict[str, Any]]:
    """Extract non-empty front/back/legacy text from a Sign or HangingSign BlockEntity."""
    be_id = nbt_str(be["id"]) if "id" in be else ""
    if "Sign" not in be_id:
        return []

    x = nbt_int(be["x"]) if "x" in be else 0
    y = nbt_int(be["y"]) if "y" in be else 0
    z = nbt_int(be["z"]) if "z" in be else 0

    found: list[dict[str, Any]] = []
    # Modern Bedrock 1.20+ format
    for side in ("FrontText", "BackText"):
        if side in be and isinstance(be[side], nbt.CompoundTag):
            side_tag = be[side]
            if "Text" in side_tag:
                txt = nbt_str(side_tag["Text"]).strip()
                if txt:
                    found.append(
                        {"x": x, "y": y, "z": z, "id": be_id, "side": side, "text": txt}
                    )

    # Legacy Bedrock format (pre-1.20)
    if not found and "Text" in be:
        txt = nbt_str(be["Text"]).strip()
        if txt:
            found.append({"x": x, "y": y, "z": z, "id": be_id, "side": "Legacy", "text": txt})

    if not found:
        legacy_lines = [
            nbt_str(be[f"Text{i}"]).strip()
            for i in range(1, 5)
            if f"Text{i}" in be and nbt_str(be[f"Text{i}"]).strip()
        ]
        if legacy_lines:
            found.append(
                {
                    "x": x,
                    "y": y,
                    "z": z,
                    "id": be_id,
                    "side": "LegacyLines",
                    "text": "\n".join(legacy_lines),
                }
            )

    return found


def best_64x64_window(
    built_grid: np.ndarray, be_grid: np.ndarray, x_min: int, z_min: int
) -> dict[str, Any]:
    """Find exact 64x64 block bounding box maximizing built_blocks + weight * block_entities."""
    score_grid = built_grid.astype(np.int64) + BLOCK_ENTITY_WEIGHT * be_grid.astype(np.int64)

    def window_sums(arr: np.ndarray, w: int) -> np.ndarray:
        cs = np.pad(arr, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
        return cs[w:, w:] - cs[:-w, w:] - cs[w:, :-w] + cs[:-w, :-w]

    win_score = window_sums(score_grid, WINDOW_SIZE)
    win_built = window_sums(built_grid.astype(np.int64), WINDOW_SIZE)
    win_be = window_sums(be_grid.astype(np.int64), WINDOW_SIZE)

    best_idx = int(np.argmax(win_score))
    best_lx, best_lz = divmod(best_idx, win_score.shape[1])

    bx0 = x_min + best_lx
    bz0 = z_min + best_lz
    return {
        "x_min": bx0,
        "x_max": bx0 + WINDOW_SIZE - 1,
        "z_min": bz0,
        "z_max": bz0 + WINDOW_SIZE - 1,
        "center_x": bx0 + WINDOW_SIZE // 2,
        "center_z": bz0 + WINDOW_SIZE // 2,
        "built_blocks": int(win_built[best_lx, best_lz]),
        "block_entities": int(win_be[best_lx, best_lz]),
        "score": int(win_score[best_lx, best_lz]),
    }


def inspect_cluster(db: leveldb.LevelDB, cluster: dict[str, Any]) -> dict[str, Any]:
    x_min, x_max = cluster["x_min"], cluster["x_max"]
    z_min, z_max = cluster["z_min"], cluster["z_max"]
    width_x = x_max - x_min + 1
    width_z = z_max - z_min + 1

    cx_min, cx_max = x_min // 16, x_max // 16
    cz_min, cz_max = z_min // 16, z_max // 16

    built_grid = np.zeros((width_x, width_z), dtype=np.int32)
    be_grid = np.zeros((width_x, width_z), dtype=np.int32)

    subchunks_parsed = 0
    subchunk_versions: Counter[int] = Counter()
    be_types_all: Counter[str] = Counter()
    be_records: list[tuple[int, int, int, str]] = []
    signs: list[dict[str, Any]] = []
    # Track built block types per chunk to summarize winning box afterward
    chunk_built_counts: dict[tuple[int, int], Counter[str]] = {}

    for cx in range(cx_min, cx_max + 1):
        for cz in range(cz_min, cz_max + 1):
            base_lx = cx * 16 - x_min
            base_lz = cz * 16 - z_min

            # 1. Scan subchunks y = -4..19
            c_counter: Counter[str] = Counter()
            for sub_y in range(-4, 20):
                key = struct.pack("<iiBb", cx, cz, TAG_SUBCHUNK, sub_y)
                try:
                    raw = db.get(key)
                except KeyError:
                    continue
                if not raw:
                    continue
                subchunk_versions[raw[0]] += 1
                parsed = parse_subchunk_layer0(raw)
                if parsed is None:
                    continue
                subchunks_parsed += 1
                palette_names, indices = parsed

                built_mask = np.array([is_built_block(n) for n in palette_names], dtype=bool)
                if not built_mask.any():
                    continue

                if indices is None:
                    # Uniform subchunk of a built block
                    built_grid[base_lx : base_lx + 16, base_lz : base_lz + 16] += 16
                    c_counter[palette_names[0]] += 4096
                elif indices.size == 4096:
                    # Valid palette range guard
                    in_range = indices < len(built_mask)
                    is_b = np.zeros(4096, dtype=bool)
                    is_b[in_range] = built_mask[indices[in_range]]
                    if is_b.any():
                        # Bedrock XZY layout: shape (16, 16, 16) -> sum over Y axis (axis=2)
                        col_counts = is_b.reshape(16, 16, 16).sum(axis=2)
                        built_grid[base_lx : base_lx + 16, base_lz : base_lz + 16] += col_counts
                        # Tally block names
                        b_ids, b_cnts = np.unique(indices[is_b], return_counts=True)
                        for pid, cnt in zip(b_ids.tolist(), b_cnts.tolist()):
                            c_counter[palette_names[pid]] += cnt

            if c_counter:
                chunk_built_counts[(cx, cz)] = c_counter

            # 2. Scan BlockEntities (0x31)
            be_key = struct.pack("<iiB", cx, cz, TAG_BLOCK_ENTITY)
            try:
                be_raw = db.get(be_key)
            except KeyError:
                be_raw = None
            if be_raw:
                for be in read_nbt_stream(be_raw):
                    be_id = nbt_str(be["id"]) if "id" in be else "Unknown"
                    bx = nbt_int(be["x"]) if "x" in be else cx * 16
                    by = nbt_int(be["y"]) if "y" in be else 0
                    bz = nbt_int(be["z"]) if "z" in be else cz * 16
                    be_types_all[be_id] += 1
                    be_records.append((bx, by, bz, be_id))
                    lx = bx - x_min
                    lz = bz - z_min
                    if 0 <= lx < width_x and 0 <= lz < width_z:
                        be_grid[lx, lz] += 1
                    signs.extend(extract_sign_texts(be))

    hotspot = best_64x64_window(built_grid, be_grid, x_min, z_min)

    # Summarize BlockEntity types & top built blocks overlapping the winning 64x64 box
    hx0, hx1 = hotspot["x_min"], hotspot["x_max"]
    hz0, hz1 = hotspot["z_min"], hotspot["z_max"]
    hotspot_be_types = Counter(
        be_id for (bx, _by, bz, be_id) in be_records if hx0 <= bx <= hx1 and hz0 <= bz <= hz1
    )
    hotspot_blocks: Counter[str] = Counter()
    for (cx, cz), cnt in chunk_built_counts.items():
        if cx * 16 + 15 >= hx0 and cx * 16 <= hx1 and cz * 16 + 15 >= hz0 and cz * 16 <= hz1:
            hotspot_blocks.update(cnt)

    signs.sort(key=lambda s: (s["x"], s["z"], s["y"], s["side"]))

    return {
        "cluster_id": cluster["id"],
        "name": cluster["name"],
        "region_bounds": {
            "x_min": x_min,
            "x_max": x_max,
            "z_min": z_min,
            "z_max": z_max,
        },
        "subchunks_parsed": subchunks_parsed,
        "subchunk_versions": {str(k): v for k, v in sorted(subchunk_versions.items())},
        "total_built_blocks": int(built_grid.sum()),
        "total_block_entities": len(be_records),
        "top_block_entity_types_region": dict(be_types_all.most_common(10)),
        "hotspot_64x64": hotspot,
        "hotspot_block_entity_types": dict(hotspot_be_types.most_common(10)),
        "hotspot_top_built_blocks_nearby_chunks": dict(hotspot_blocks.most_common(10)),
        "signs": signs,
    }


def main() -> int:
    world_root = find_world_root(WORK_COPY)
    db = leveldb.LevelDB(str(world_root / "db"))
    try:
        results = [inspect_cluster(db, c) for c in CLUSTERS]
    finally:
        db.close()

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(json.dumps({"clusters": results}, indent=2), encoding="utf-8")

    print("=== Cluster 64x64 Hotspot Summary ===")
    print(
        f"{'Cluster':<11} {'64x64 Bounds (X, Z)':<29} {'Center':<15} "
        f"{'Built Blks':>10} {'Hotspot BE':>10} {'Signs':>6}"
    )
    for r in results:
        h = r["hotspot_64x64"]
        bounds = f"X[{h['x_min']}..{h['x_max']}] Z[{h['z_min']}..{h['z_max']}]"
        center = f"({h['center_x']}, {h['center_z']})"
        print(
            f"{r['name']:<11} {bounds:<29} {center:<15} "
            f"{h['built_blocks']:>10,} {h['block_entities']:>10,} {len(r['signs']):>6}"
        )

    print("\n=== Top Built Blocks & BlockEntities in Hotspot ===")
    for r in results:
        top_be = ", ".join(f"{k}:{v}" for k, v in list(r["hotspot_block_entity_types"].items())[:6])
        top_blk = ", ".join(
            f"{k.replace('minecraft:', '')}:{v}"
            for k, v in list(r["hotspot_top_built_blocks_nearby_chunks"].items())[:6]
        )
        print(f"{r['name']} (subchunk vers {r['subchunk_versions']}):")
        print(f"  Hotspot BEs:    {top_be or 'none'}")
        print(f"  Nearby blocks:  {top_blk or 'none'}")

    print("\n=== Readable Sign Text ===")
    for r in results:
        print(f"\n[{r['name']}] ({len(r['signs'])} non-empty sign faces)")
        if not r["signs"]:
            print("  (none)")
            continue
        for s in r["signs"]:
            text_one_line = " | ".join(line.strip() for line in s["text"].splitlines() if line.strip())
            print(f"  ({s['x']}, {s['y']}, {s['z']}) [{s['id']}/{s['side']}]: {text_one_line}")

    print(f"\nSaved full summary to {OUTPUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
