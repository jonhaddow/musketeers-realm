#!/usr/bin/env python3
"""Lightweight inspection of a Minecraft Bedrock Realm backup."""

from __future__ import annotations

import json
import struct
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import amulet.nbt as nbt
import leveldb

REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_ZIP = REPO_ROOT / "data" / "raw" / "Musketeers_realm.zip"
WORK_COPY = REPO_ROOT / "data" / "work_copy"

# Valid Overworld coordinate range in chunks (±30M blocks / 16)
MAX_CHUNK_COORD = 1_875_000

# Bedrock LevelDB chunk tag bytes
TAG_DATA_2D = 43
TAG_VERSION = 44
TAG_DATA_3D = 45
TAG_SUBCHUNK = 47
TAG_BLOCK_ENTITY = 49
TAG_ENTITY = 50
TAG_FINALIZED_STATE = 54
TAG_LEGACY_VERSION = 118

KNOWN_OVERWORLD_TAGS = {
    TAG_DATA_2D,
    TAG_VERSION,
    TAG_DATA_3D,
    TAG_BLOCK_ENTITY,
    TAG_ENTITY,
    TAG_FINALIZED_STATE,
    TAG_LEGACY_VERSION,
}

# Cluster parameters (in chunks; 1 chunk = 16 blocks)
CELL_SIZE_CHUNKS = 16        # 256 x 256 block region
MIN_SEPARATION_CHUNKS = 24   # 384 blocks between reported cluster centers
TOP_CLUSTERS = 10


def ensure_extracted(zip_path: Path, dest_dir: Path) -> Path:
    """Extract zip_path into dest_dir if not already extracted. Return world root."""
    if not zip_path.exists():
        raise FileNotFoundError(f"Archive not found: {zip_path}")

    existing_root = find_world_root(dest_dir) if dest_dir.exists() else None
    if existing_root is not None:
        return existing_root

    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dest_dir)

    world_root = find_world_root(dest_dir)
    if world_root is None:
        raise RuntimeError(f"Could not find level.dat and db/ under {dest_dir}")
    return world_root


def find_world_root(base_dir: Path) -> Path | None:
    """Locate the directory containing level.dat and db/."""
    if (base_dir / "level.dat").is_file() and (base_dir / "db").is_dir():
        return base_dir
    for level_dat in base_dir.rglob("level.dat"):
        candidate = level_dat.parent
        if (candidate / "db").is_dir():
            return candidate
    return None


def read_text_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace").strip()


def read_json_file(path: Path) -> Any:
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def nbt_to_python(tag: Any) -> Any:
    """Convert an amulet.nbt tag to plain Python primitives."""
    if isinstance(tag, nbt.NamedTag):
        return nbt_to_python(tag.tag)
    if isinstance(tag, nbt.CompoundTag):
        return {str(k): nbt_to_python(v) for k, v in tag.items()}
    if isinstance(tag, nbt.ListTag):
        return [nbt_to_python(v) for v in tag]
    if hasattr(tag, "py_int"):
        return tag.py_int
    if hasattr(tag, "py_float"):
        return tag.py_float
    if hasattr(tag, "py_str"):
        return tag.py_str
    if hasattr(tag, "py_data"):
        return tag.py_data
    try:
        return int(tag)
    except (TypeError, ValueError):
        pass
    try:
        return float(tag)
    except (TypeError, ValueError):
        pass
    return str(tag)


def read_level_dat(level_dat_path: Path) -> dict[str, Any]:
    """Parse Bedrock level.dat (8-byte LE header + LE NBT compound)."""
    raw = level_dat_path.read_bytes()
    if len(raw) < 8:
        raise ValueError("level.dat too small")

    storage_version, payload_len = struct.unpack_from("<II", raw, 0)
    payload = raw[8 : 8 + payload_len]
    named_tag = nbt.read_nbt(payload, preset=nbt.bedrock_encoding)
    root = named_tag.tag

    def get_val(key: str, default: Any = None) -> Any:
        if key in root:
            return nbt_to_python(root[key])
        return default

    last_played = get_val("LastPlayed")
    last_played_iso = None
    if isinstance(last_played, int) and last_played > 0:
        last_played_iso = datetime.fromtimestamp(last_played, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )

    time_ticks = get_val("Time")
    current_tick = get_val("currentTick")
    days_elapsed = round(time_ticks / 24000, 2) if isinstance(time_ticks, int) else None
    hours_played = round(current_tick / 20 / 3600, 1) if isinstance(current_tick, int) else None

    return {
        "header_storage_version": storage_version,
        "level_name": get_val("LevelName"),
        "spawn": {
            "x": get_val("SpawnX"),
            "y": get_val("SpawnY"),
            "z": get_val("SpawnZ"),
        },
        "game_version": {
            "lastOpenedWithVersion": get_val("lastOpenedWithVersion"),
            "MinimumCompatibleClientVersion": get_val("MinimumCompatibleClientVersion"),
            "InventoryVersion": get_val("InventoryVersion"),
            "StorageVersion": get_val("StorageVersion"),
        },
        "ticks": {
            "Time": time_ticks,
            "in_game_days": days_elapsed,
            "currentTick": current_tick,
            "approx_loaded_hours": hours_played,
            "LastPlayed": last_played,
            "LastPlayed_utc": last_played_iso,
        },
        "game_mode": get_val("GameType"),
        "difficulty": get_val("Difficulty"),
        "seed": get_val("RandomSeed"),
    }


def scan_overworld_chunks(db_dir: Path) -> dict[str, Any]:
    """Scan LevelDB keys for Overworld chunks, bounding box, and dense clusters."""
    db = leveldb.LevelDB(str(db_dir))
    try:
        chunks: set[tuple[int, int]] = set()
        subchunk_counts: dict[tuple[int, int], int] = defaultdict(int)
        block_entity_chunks: set[tuple[int, int]] = set()
        total_keys = 0

        for key in db.keys():
            total_keys += 1
            klen = len(key)
            if klen == 9:
                cx, cz, tag = struct.unpack("<iiB", key)
                if (
                    tag in KNOWN_OVERWORLD_TAGS
                    and abs(cx) <= MAX_CHUNK_COORD
                    and abs(cz) <= MAX_CHUNK_COORD
                ):
                    if tag in (TAG_VERSION, TAG_LEGACY_VERSION):
                        chunks.add((cx, cz))
                    elif tag == TAG_BLOCK_ENTITY:
                        block_entity_chunks.add((cx, cz))
                        chunks.add((cx, cz))
            elif klen == 10:
                cx, cz, tag, sub_y = struct.unpack("<iiBb", key)
                if (
                    tag == TAG_SUBCHUNK
                    and -8 <= sub_y <= 24
                    and abs(cx) <= MAX_CHUNK_COORD
                    and abs(cz) <= MAX_CHUNK_COORD
                ):
                    chunks.add((cx, cz))
                    subchunk_counts[(cx, cz)] += 1
    finally:
        db.close()

    if not chunks:
        return {
            "total_db_keys": total_keys,
            "overworld_chunk_count": 0,
            "bounding_box_chunks": None,
            "bounding_box_blocks": None,
            "top_clusters": [],
        }

    xs = [c[0] for c in chunks]
    zs = [c[1] for c in chunks]
    min_cx, max_cx = min(xs), max(xs)
    min_cz, max_cz = min(zs), max(zs)

    # Bin chunks into CELL_SIZE_CHUNKS x CELL_SIZE_CHUNKS cells
    cells: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for cx, cz in chunks:
        cells[(cx // CELL_SIZE_CHUNKS, cz // CELL_SIZE_CHUNKS)].append((cx, cz))

    # Score each cell by local 3x3 cell neighborhood (or single cell density + block entities)
    # Using single 16x16-chunk (256x256-block) cells, ranked by chunk count, then block-entity chunks, then subchunks.
    scored_cells = []
    for (gx, gz), cell_chunks in cells.items():
        n_chunks = len(cell_chunks)
        n_be = sum(1 for c in cell_chunks if c in block_entity_chunks)
        n_sub = sum(subchunk_counts.get(c, 0) for c in cell_chunks)
        avg_cx = sum(c[0] for c in cell_chunks) / n_chunks
        avg_cz = sum(c[1] for c in cell_chunks) / n_chunks
        # Primary density score: chunk count; weighted tie-break by block-entity chunks & subchunks
        scored_cells.append(
            {
                "cell": (gx, gz),
                "chunk_count": n_chunks,
                "block_entity_chunks": n_be,
                "subchunk_count": n_sub,
                "center_cx": avg_cx,
                "center_cz": avg_cz,
                "chunks": cell_chunks,
            }
        )

    scored_cells.sort(
        key=lambda item: (item["chunk_count"], item["block_entity_chunks"], item["subchunk_count"]),
        reverse=True,
    )

    # Greedy non-maximum suppression so top 10 represent distinct locations
    selected = []
    sep_sq = MIN_SEPARATION_CHUNKS * MIN_SEPARATION_CHUNKS
    for item in scored_cells:
        if len(selected) >= TOP_CLUSTERS:
            break
        cx, cz = item["center_cx"], item["center_cz"]
        if any(
            (cx - s["center_cx"]) ** 2 + (cz - s["center_cz"]) ** 2 < sep_sq
            for s in selected
        ):
            continue
        cxs = [c[0] for c in item["chunks"]]
        czs = [c[1] for c in item["chunks"]]
        selected.append(
            {
                "rank": len(selected) + 1,
                "center_cx": cx,
                "center_cz": cz,
                "center_block": (int(round(cx * 16 + 8)), int(round(cz * 16 + 8))),
                "block_bounds": {
                    "x_min": min(cxs) * 16,
                    "x_max": max(cxs) * 16 + 15,
                    "z_min": min(czs) * 16,
                    "z_max": max(czs) * 16 + 15,
                },
                "chunk_count": item["chunk_count"],
                "max_possible_chunks": CELL_SIZE_CHUNKS * CELL_SIZE_CHUNKS,
                "block_entity_chunks": item["block_entity_chunks"],
                "subchunk_count": item["subchunk_count"],
            }
        )

    for s in selected:
        del s["center_cx"]
        del s["center_cz"]

    return {
        "total_db_keys": total_keys,
        "overworld_chunk_count": len(chunks),
        "overworld_block_entity_chunks": len(block_entity_chunks),
        "bounding_box_chunks": {
            "min_x": min_cx,
            "max_x": max_cx,
            "min_z": min_cz,
            "max_z": max_cz,
        },
        "bounding_box_blocks": {
            "min_x": min_cx * 16,
            "max_x": max_cx * 16 + 15,
            "min_z": min_cz * 16,
            "max_z": max_cz * 16 + 15,
        },
        "cluster_cell_chunks": CELL_SIZE_CHUNKS,
        "cluster_min_separation_blocks": MIN_SEPARATION_CHUNKS * 16,
        "top_clusters": selected,
    }


def format_packs(packs: Any) -> str:
    if packs is None:
        return "None (file not present)"
    if not packs:
        return "None (empty list)"
    lines = []
    for p in packs:
        if isinstance(p, dict):
            pid = p.get("pack_id", "?")
            ver = p.get("version", "?")
            lines.append(f"  - {pid} (v{ver})")
        else:
            lines.append(f"  - {p}")
    return "\n".join(lines)


def main() -> int:
    world_root = ensure_extracted(RAW_ZIP, WORK_COPY)

    levelname = read_text_file(world_root / "levelname.txt")
    behavior_packs = read_json_file(world_root / "world_behavior_packs.json")
    resource_packs = read_json_file(world_root / "world_resource_packs.json")
    level_meta = read_level_dat(world_root / "level.dat")
    chunk_stats = scan_overworld_chunks(world_root / "db")

    print("=== World Metadata ===")
    print(f"World root:       {world_root}")
    print(f"levelname.txt:    {levelname or '(missing)'}")
    print(f"level.dat Name:   {level_meta['level_name']}")
    sp = level_meta["spawn"]
    print(f"Spawn (X, Y, Z):  ({sp['x']}, {sp['y']}, {sp['z']})")
    gv = level_meta["game_version"]
    print(f"Last opened ver:  {gv['lastOpenedWithVersion']}")
    print(f"Min client ver:   {gv['MinimumCompatibleClientVersion']}")
    print(f"Inventory ver:    {gv['InventoryVersion']}")
    print(f"Storage version:  {gv['StorageVersion']} (header: {level_meta['header_storage_version']})")
    tk = level_meta["ticks"]
    print(f"Time (ticks):     {tk['Time']} (~{tk['in_game_days']} in-game days)")
    print(f"currentTick:      {tk['currentTick']} (~{tk['approx_loaded_hours']} hrs loaded)")
    print(f"LastPlayed:       {tk['LastPlayed_utc'] or tk['LastPlayed']}")
    print(f"GameMode / Diff:  {level_meta['game_mode']} / {level_meta['difficulty']}")
    print(f"Seed:             {level_meta['seed']}")

    print("\n=== Packs ===")
    print("Behavior packs:")
    print(format_packs(behavior_packs))
    print("Resource packs:")
    print(format_packs(resource_packs))

    print("\n=== Overworld Chunk Scan ===")
    print(f"Total LevelDB keys:         {chunk_stats['total_db_keys']:,}")
    print(f"Explored Overworld chunks:  {chunk_stats['overworld_chunk_count']:,}")
    print(f"Chunks with BlockEntities:  {chunk_stats['overworld_block_entity_chunks']:,}")
    bb_c = chunk_stats["bounding_box_chunks"]
    bb_b = chunk_stats["bounding_box_blocks"]
    if bb_c and bb_b:
        print(
            f"Chunk bounds:               X [{bb_c['min_x']:,} .. {bb_c['max_x']:,}], "
            f"Z [{bb_c['min_z']:,} .. {bb_c['max_z']:,}]"
        )
        print(
            f"Block bounds:               X [{bb_b['min_x']:,} .. {bb_b['max_x']:,}], "
            f"Z [{bb_b['min_z']:,} .. {bb_b['max_z']:,}]"
        )

    print(
        f"\n=== Top {len(chunk_stats['top_clusters'])} Densest Overworld Chunk Clusters "
        f"({chunk_stats['cluster_cell_chunks']}x{chunk_stats['cluster_cell_chunks']} chunk regions, "
        f">={chunk_stats['cluster_min_separation_blocks']} blocks apart) ==="
    )
    print(
        f"{'#':>2}  {'Center (X, Z)':>18}  {'Chunks':>8}  {'BE Chunks':>9}  "
        f"{'Subchunks':>9}  {'Block Bounds (X, Z)'}"
    )
    for cl in chunk_stats["top_clusters"]:
        bx, bz = cl["center_block"]
        b = cl["block_bounds"]
        bounds_str = f"X[{b['x_min']}..{b['x_max']}] Z[{b['z_min']}..{b['z_max']}]"
        print(
            f"{cl['rank']:>2}  ({bx:>7}, {bz:>7})  "
            f"{cl['chunk_count']:>4}/{cl['max_possible_chunks']:<3}  "
            f"{cl['block_entity_chunks']:>9}  "
            f"{cl['subchunk_count']:>9}  {bounds_str}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
