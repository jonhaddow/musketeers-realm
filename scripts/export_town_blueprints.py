#!/usr/bin/env python3
"""Scan Slateport Upon Bailton, render a shaded relief town map, segment buildings,
and export per-building LEGO blueprints + manifest.json."""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import zlib
from collections import Counter, deque
from pathlib import Path
from typing import Any

import leveldb
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from export_lego_slateport import (
    FOOTPRINTS_EVEN,
    FOOTPRINTS_ODD,
    SKIP_BLOCKS,
    map_block_to_lego,
    parse_subchunk_layer0,
)
from zoom_cluster import extract_sign_texts, read_nbt_stream

REPO_ROOT = SCRIPT_DIR.parent
TAG_SUBCHUNK = 47  # 0x2F
TAG_BLOCK_ENTITY = 49  # 0x31

# Default wider Slateport bounds: snowy biome (west) through Slateport to 64 Zoo Lane (east)
DEFAULT_X_MIN, DEFAULT_X_MAX = -2048, 896
DEFAULT_Z_MIN, DEFAULT_Z_MAX = -384, 640
SCAN_SUB_Y_MIN, SCAN_SUB_Y_MAX = 0, 15  # Y = 0..255
SURFACE_Y_MIN = 62  # Sea level; ignore underground tunnels/mineshafts during segmentation
MIN_BUILT_BLOCKS = 25

# Named regions whose segmented clusters are combined into one diorama:
# (display_name, x_min, x_max, z_min, z_max)
MERGED_REGIONS: list[tuple[str, int, int, int, int]] = [
    ("Santa vs Snow Robot", -1575, -1500, 158, 196),
    ("Slateport Ship", -815, -568, -228, -180),
]

# Architectural block substrings for building segmentation
# (intentionally excludes natural terrain, water, crops, and flat roads/paths)
ARCH_SUBSTRINGS = (
    "planks",
    "stripped_",
    "_slab",
    "_stairs",
    "_door",
    "_trapdoor",
    "_fence_gate",
    "stonebrick",
    "stone_brick",
    "deepslate_brick",
    "deepslate_tile",
    "polished_",
    "chiseled_",
    "smooth_stone",
    "brick_block",
    "bricks",
    "nether_brick",
    "mud_brick",
    "quartz_block",
    "purpur",
    "prismarine_brick",
    "cut_copper",
    "copper_block",
    "copper_grate",
    "copper_bulb",
    "concrete",
    "glazed_terracotta",
    "stained_hardened_clay",
    "terracotta",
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
    "blast_furnace",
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
    "cauldron",
    "beacon",
    "bookshelf",
    "bed",
    "bell",
    "jukebox",
    "noteblock",
    "lantern",
    "glowstone",
    "redstone_lamp",
    "end_rod",
    "banner",
    "scaffolding",
    "hay_block",
    "shelf",
    "wall",
    "fence",
    "iron_block",
    "gold_block",
    "diamond_block",
    "emerald_block",
    "lapis_block",
    "coal_block",
    "redstone_block",
    "netherite_block",
    "nether_wart_block",
    "warped_wart_block",
    "obsidian",
    "bone_block",
)

ROAD_OR_NATURAL_EXACT = {
    "grass_path",
    "dirt_path",
    "farmland",
    "gravel",
    "coarse_dirt",
    "cobblestone",
    "mossy_cobblestone",
    "stone",
    "dirt",
    "grass_block",
    "grass",
    "sand",
    "red_sand",
    "sandstone",
    "water",
    "flowing_water",
    "lava",
    "flowing_lava",
    "bedrock",
    "rail",
    "golden_rail",
    "detector_rail",
    "activator_rail",
}

FORMAT_CODE_RE = re.compile(r"§.")
SLUG_RE = re.compile(r"[^a-z0-9]+")


def resolve_default_db() -> Path:
    rel = Path("data") / "work_copy" / "l6AhtWY9pQw=" / "db"
    candidate = REPO_ROOT / rel
    if candidate.is_dir():
        return candidate
    # Worktree fallback: <repo>/.worktrees/<branch> -> <repo>/data/...
    parent_candidate = REPO_ROOT.parent.parent / rel
    if parent_candidate.is_dir():
        return parent_candidate
    return candidate


def is_arch_block(short: str) -> bool:
    if short in SKIP_BLOCKS or short in ROAD_OR_NATURAL_EXACT:
        return False
    if short.startswith("infested_"):
        return False
    if "leaves" in short or "sapling" in short or "flower" in short:
        return False
    return any(tok in short for tok in ARCH_SUBSTRINGS)


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def surface_block_rgb(short: str) -> tuple[int, int, int]:
    """Pleasant top-down cartographic RGB color for a Minecraft surface block."""
    if "water" in short:
        return (46, 118, 184)
    if "lava" in short:
        return (232, 102, 26)
    if short in ("grass_block", "grass"):
        return (104, 156, 74)
    if short in ("grass_path", "dirt_path"):
        return (176, 148, 98)
    if "leaves" in short or "vine" in short or "azalea" in short:
        if "birch" in short:
            return (106, 142, 74)
        if "spruce" in short:
            return (64, 98, 66)
        if "cherry" in short:
            return (224, 162, 186)
        return (74, 120, 56)
    if "sand" in short and "stone" not in short:
        return (218, 204, 152)
    if "sandstone" in short:
        return (206, 190, 138)
    if "dirt" in short or "mud" in short or "farmland" in short:
        return (134, 96, 67)
    if "snow" in short or "ice" in short:
        return (234, 240, 246)
    if "gravel" in short or "cobble" in short or "stone" in short or "andesite" in short:
        if "deepslate" in short:
            return (78, 82, 90)
        if "brick" in short:
            return (132, 136, 142)
        return (144, 148, 152)

    info = map_block_to_lego(short)
    if info is not None:
        return hex_to_rgb(info[0])
    return (140, 144, 150)


def write_png_rgb(path: Path, rgb: np.ndarray) -> None:
    """Write an (H, W, 3) uint8 numpy array to a valid PNG file without Pillow."""
    h, w, c = rgb.shape
    assert c == 3 and rgb.dtype == np.uint8

    # Prepend filter byte 0 to each scanline
    raw_rows = np.concatenate(
        [np.zeros((h, 1), dtype=np.uint8), rgb.reshape(h, w * 3)], axis=1
    ).tobytes()
    compressed = zlib.compress(raw_rows, level=6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def clean_sign_text(text: str) -> str:
    cleaned = FORMAT_CODE_RE.sub("", text)
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    return " ".join(lines).strip()


def slugify(text: str) -> str:
    s = SLUG_RE.sub("-", text.lower()).strip("-")
    return s[:48] or "building"


def convex_hull_2d(points: list[tuple[int, int]]) -> list[list[int]]:
    """Monotone chain convex hull on 2D integer (x, z) points."""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return [[p[0], p[1]] for p in pts]

    def cross(o: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> int:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper: list[tuple[int, int]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    hull = lower[:-1] + upper[:-1]
    return [[p[0], p[1]] for p in hull]


def scan_region(
    db_path: Path, x_min: int, x_max: int, z_min: int, z_max: int
) -> tuple[
    np.ndarray,
    list[str],
    list[dict[str, Any]],
    tuple[int, int, int, int],
]:
    """
    Scan Bedrock LevelDB over [x_min..x_max, z_min..z_max] and Y[0..255].
    Returns:
      - grid: uint16 array of shape (size_x, size_y, size_z), 0 = air/skip
      - palette: list of short block names indexed by grid value (palette[0] == "air")
      - signs: list of {x, y, z, text} dicts
      - trimmed_bounds: (tx_min, tx_max, tz_min, tz_max) after trimming empty outer chunks
    """
    cx_min, cx_max = x_min // 16, x_max // 16
    cz_min, cz_max = z_min // 16, z_max // 16

    size_x = x_max - x_min + 1
    size_z = z_max - z_min + 1
    y_min_scan = SCAN_SUB_Y_MIN * 16
    size_y = (SCAN_SUB_Y_MAX - SCAN_SUB_Y_MIN + 1) * 16

    grid = np.zeros((size_x, size_y, size_z), dtype=np.uint16)
    palette: list[str] = ["air"]
    palette_map: dict[str, int] = {"air": 0}
    signs: list[dict[str, Any]] = []
    seen_sign_keys: set[tuple[int, int, int, str]] = set()
    populated_chunks: list[tuple[int, int]] = []

    def get_pid(short: str) -> int:
        if short in SKIP_BLOCKS:
            return 0
        pid = palette_map.get(short)
        if pid is None:
            pid = len(palette)
            palette.append(short)
            palette_map[short] = pid
        return pid

    db = leveldb.LevelDB(str(db_path))
    try:
        for cx in range(cx_min, cx_max + 1):
            for cz in range(cz_min, cz_max + 1):
                wx0, wz0 = cx * 16, cz * 16
                lx0 = max(0, x_min - wx0)
                lx1 = min(15, x_max - wx0)
                lz0 = max(0, z_min - wz0)
                lz1 = min(15, z_max - wz0)

                gx0 = wx0 + lx0 - x_min
                gx1 = wx0 + lx1 - x_min + 1
                gz0 = wz0 + lz0 - z_min
                gz1 = wz0 + lz1 - z_min + 1

                chunk_has_data = False
                for sub_y in range(SCAN_SUB_Y_MIN, SCAN_SUB_Y_MAX + 1):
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
                    chunk_has_data = True
                    palette_names, indices = parsed
                    local_to_global = np.array(
                        [get_pid(n.split(":", 1)[-1]) for n in palette_names], dtype=np.uint16
                    )
                    if not np.any(local_to_global):
                        continue

                    gy0 = sub_y * 16 - y_min_scan
                    gy1 = gy0 + 16
                    if indices is None:
                        grid[gx0:gx1, gy0:gy1, gz0:gz1] = local_to_global[0]
                    else:
                        # Bedrock subchunk order is (x, z, y)
                        sub = indices.reshape(16, 16, 16)[lx0 : lx1 + 1, lz0 : lz1 + 1, :]
                        mapped_sub = local_to_global[sub]
                        # Transpose (x, z, y) -> (x, y, z)
                        grid[gx0:gx1, gy0:gy1, gz0:gz1] = mapped_sub.transpose(0, 2, 1)

                if chunk_has_data:
                    populated_chunks.append((cx, cz))

                # BlockEntities (0x31) for signs
                be_key = struct.pack("<iiB", cx, cz, TAG_BLOCK_ENTITY)
                try:
                    be_raw = db.get(be_key)
                except KeyError:
                    be_raw = None
                if be_raw:
                    for tag in read_nbt_stream(be_raw):
                        for s in extract_sign_texts(tag):
                            sx, sy, sz = s["x"], s["y"], s["z"]
                            if x_min <= sx <= x_max and z_min <= sz <= z_max:
                                text = clean_sign_text(s["text"])
                                if not text:
                                    continue
                                skey = (sx, sy, sz, text)
                                if skey not in seen_sign_keys:
                                    seen_sign_keys.add(skey)
                                    signs.append({"x": sx, "y": sy, "z": sz, "text": text})
    finally:
        db.close()

    # Auto-trim empty outer chunks
    if populated_chunks:
        pcx_min = min(c[0] for c in populated_chunks)
        pcx_max = max(c[0] for c in populated_chunks)
        pcz_min = min(c[1] for c in populated_chunks)
        pcz_max = max(c[1] for c in populated_chunks)
        tx_min = max(x_min, pcx_min * 16)
        tx_max = min(x_max, pcx_max * 16 + 15)
        tz_min = max(z_min, pcz_min * 16)
        tz_max = min(z_max, pcz_max * 16 + 15)
        grid = grid[
            tx_min - x_min : tx_max - x_min + 1,
            :,
            tz_min - z_min : tz_max - z_min + 1,
        ]
    else:
        tx_min, tx_max, tz_min, tz_max = x_min, x_max, z_min, z_max

    signs.sort(key=lambda s: (s["x"], s["z"], s["y"]))
    return grid, palette, signs, (tx_min, tx_max, tz_min, tz_max)


def render_town_map(
    grid: np.ndarray, palette: list[str], out_png: Path
) -> tuple[int, int]:
    """Render top-down shaded relief town map PNG. Image orientation: +X right, +Z down."""
    size_x, size_y, size_z = grid.shape

    # Highest non-air block per (x, z)
    non_air = grid != 0
    has_any = non_air.any(axis=1)  # (size_x, size_z)
    # Reverse along Y to find highest index via argmax
    rev_argmax = np.argmax(non_air[:, ::-1, :], axis=1)
    top_y = np.where(has_any, size_y - 1 - rev_argmax, 0)

    ix = np.arange(size_x)[:, None]
    iz = np.arange(size_z)[None, :]
    top_pid = np.where(has_any, grid[ix, top_y, iz], 0)

    # Palette RGB lookup table
    lut = np.zeros((len(palette), 3), dtype=np.float32)
    lut[0] = (18, 22, 30)  # empty/void dark slate
    for pid, short in enumerate(palette):
        if pid == 0:
            continue
        lut[pid] = surface_block_rgb(short)

    # Transpose to image layout (H=size_z, W=size_x, 3)
    rgb = lut[top_pid.T]  # (size_z, size_x, 3)
    hmap = top_y.T.astype(np.float32)  # (size_z, size_x)

    # NW directional hillshading
    dz = np.zeros_like(hmap)
    dx = np.zeros_like(hmap)
    dz[1:, :] = hmap[1:, :] - hmap[:-1, :]
    dx[:, 1:] = hmap[:, 1:] - hmap[:, :-1]
    slope = -(dx * 0.55 + dz * 0.55)
    shade = np.clip(1.0 + slope * 0.11, 0.58, 1.32)

    # Subtle elevation brightness curve
    valid_heights = hmap[has_any.T]
    if valid_heights.size > 0:
        median_h = float(np.median(valid_heights))
        elev = np.clip(1.0 + (hmap - median_h) * 0.005, 0.85, 1.18)
        shade *= elev

    shaded = np.clip(rgb * shade[:, :, None], 0, 255).astype(np.uint8)
    write_png_rgb(out_png, shaded)
    return (size_x, size_z)


def segment_buildings(
    grid: np.ndarray,
    palette: list[str],
    x_min: int,
    z_min: int,
) -> list[dict[str, Any]]:
    """
    Find connected clusters of above-ground architectural structures (excluding
    natural terrain, water, underground tunnels, and flat roads/paths/curbs).
    Ignores tiny noise clusters (< MIN_BUILT_BLOCKS).
    """
    size_x, size_y, size_z = grid.shape
    arch_lut = np.array([is_arch_block(s) for s in palette], dtype=bool)
    arch_lut[0] = False

    # Only consider surface/above-ground blocks (Y >= SURFACE_Y_MIN) for segmentation
    y0_idx = max(0, SURFACE_Y_MIN - SCAN_SUB_Y_MIN * 16)
    arch_surface = arch_lut[grid[:, y0_idx:, :]]  # (size_x, surf_y, size_z)
    arch_count_2d = arch_surface.sum(axis=1)  # (size_x, size_z)

    # Compute vertical span of architectural blocks per column above surface.
    # Roads, sidewalks, and flat paths have only 1-2 blocks height; real buildings
    # have walls/roofs spanning >= 3 blocks vertically (or >= 3 stacked arch blocks).
    has_arch = arch_count_2d > 0
    surf_h = arch_surface.shape[1]
    lowest_arch = np.argmax(arch_surface, axis=1)
    highest_arch = surf_h - 1 - np.argmax(arch_surface[:, ::-1, :], axis=1)
    vertical_span = np.where(has_arch, highest_arch - lowest_arch + 1, 0)

    # Core building mask: columns with vertical architectural rise (>= 3 blocks)
    seg_mask = (arch_count_2d >= 3) | (vertical_span >= 4)

    # Allow flood-fill from core architectural blocks into tall snow-block columns
    # (e.g. snow statues/mechs with crafted accents) without seeding on natural snow.
    snow_pid = palette.index("snow") if "snow" in palette else -1
    if snow_pid >= 0:
        snow_surface = grid[:, y0_idx:, :] == snow_pid
        snow_count_2d = snow_surface.sum(axis=1)
        walk_mask = seg_mask | (snow_count_2d >= 4)
    else:
        snow_surface = None
        snow_count_2d = np.zeros((size_x, size_z), dtype=np.int32)
        walk_mask = seg_mask

    visited = np.zeros((size_x, size_z), dtype=bool)
    clusters: list[dict[str, Any]] = []

    xs_nz, zs_nz = np.nonzero(seg_mask)
    for sx, sz in zip(xs_nz.tolist(), zs_nz.tolist()):
        if visited[sx, sz]:
            continue
        q: deque[tuple[int, int]] = deque([(sx, sz)])
        visited[sx, sz] = True
        cells: list[tuple[int, int]] = []
        total_built = 0

        while q:
            cx, cz = q.popleft()
            cells.append((cx, cz))
            total_built += int(arch_count_2d[cx, cz]) + int(snow_count_2d[cx, cz])
            for nx, nz in ((cx - 1, cz), (cx + 1, cz), (cx, cz - 1), (cx, cz + 1)):
                if 0 <= nx < size_x and 0 <= nz < size_z and walk_mask[nx, nz] and not visited[nx, nz]:
                    visited[nx, nz] = True
                    q.append((nx, nz))

        if total_built < MIN_BUILT_BLOCKS:
            continue

        c_xs = [c[0] for c in cells]
        c_zs = [c[1] for c in cells]
        bx0 = max(0, min(c_xs) - 1)
        bx1 = min(size_x - 1, max(c_xs) + 1)
        bz0 = max(0, min(c_zs) - 1)
        bz1 = min(size_z - 1, max(c_zs) + 1)

        # Determine base Y and max Y from bounding-box architectural blocks + cluster snow blocks
        arch_ys = np.nonzero(arch_surface[bx0 : bx1 + 1, :, bz0 : bz1 + 1])[1] + y0_idx
        if snow_surface is not None:
            snow_ys = (
                np.nonzero(
                    snow_surface[np.array(c_xs, dtype=np.intp), :, np.array(c_zs, dtype=np.intp)]
                )[1]
                + y0_idx
            )
            if snow_ys.size:
                arch_ys = np.concatenate([arch_ys, snow_ys])
        if arch_ys.size == 0:
            continue
        low_y = int(np.percentile(arch_ys, 2))
        base_y = max(y0_idx - 1, low_y - 1)
        top_arch_y = int(arch_ys.max())
        max_y = min(size_y - 1, top_arch_y + 2)

        world_cells = [(x_min + cx, z_min + cz) for cx, cz in cells]
        polygon = convex_hull_2d(world_cells)

        clusters.append(
            {
                "gxMin": bx0,
                "gxMax": bx1,
                "gzMin": bz0,
                "gzMax": bz1,
                "gyMin": base_y,
                "gyMax": max_y,
                "builtBlocks": total_built,
                "footprintCells": len(cells),
                "polygon": polygon,
            }
        )

    # Sort largest buildings first
    clusters.sort(key=lambda c: c["builtBlocks"], reverse=True)
    return clusters


def merge_named_regions(
    clusters: list[dict[str, Any]], x_min: int, z_min: int
) -> list[dict[str, Any]]:
    """Combine segmented clusters whose centers fall inside a configured MERGED_REGIONS box."""
    if not MERGED_REGIONS:
        return clusters

    remaining = list(clusters)
    merged_out: list[dict[str, Any]] = []

    for custom_name, rx0, rx1, rz0, rz1 in MERGED_REGIONS:
        matched: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for cl in remaining:
            cx = x_min + (cl["gxMin"] + cl["gxMax"]) / 2
            cz = z_min + (cl["gzMin"] + cl["gzMax"]) / 2
            if rx0 <= cx <= rx1 and rz0 <= cz <= rz1:
                matched.append(cl)
            else:
                keep.append(cl)
        remaining = keep
        if not matched:
            continue
        all_pts = [(p[0], p[1]) for cl in matched for p in cl["polygon"]]
        merged_out.append(
            {
                "gxMin": min(cl["gxMin"] for cl in matched),
                "gxMax": max(cl["gxMax"] for cl in matched),
                "gzMin": min(cl["gzMin"] for cl in matched),
                "gzMax": max(cl["gzMax"] for cl in matched),
                "gyMin": min(cl["gyMin"] for cl in matched),
                "gyMax": max(cl["gyMax"] for cl in matched),
                "builtBlocks": sum(cl["builtBlocks"] for cl in matched),
                "footprintCells": sum(cl["footprintCells"] for cl in matched),
                "polygon": convex_hull_2d(all_pts),
                "customName": custom_name,
            }
        )

    result = remaining + merged_out
    result.sort(key=lambda c: c["builtBlocks"], reverse=True)
    return result


def pack_subgrid_to_lego(
    subgrid: np.ndarray,
    palette: list[str],
    wx_min: int,
    wy_min: int,
    wz_min: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Reuse the greedy LEGO brick-packer on a (size_x, size_y, size_z) uint16 block grid.
    """
    size_x, size_y, size_z = subgrid.shape

    # Pre-map palette entries once
    palette_lego: list[tuple[str, str, str, float, bool, str] | None] = [None]
    for short in palette[1:]:
        info = map_block_to_lego(short)
        if info is None:
            palette_lego.append(None)
        else:
            palette_lego.append((*info, short))

    opaque_lut = np.array(
        [bool(item[4]) if item is not None else False for item in palette_lego],
        dtype=bool,
    )
    valid_lut = np.array([item is not None for item in palette_lego], dtype=bool)

    opaque_grid = opaque_lut[subgrid]
    valid_grid = valid_lut[subgrid]
    raw_voxel_count = int(valid_grid.sum())

    # Vectorized interior occlusion culling (keep outer boundary faces visible)
    surrounded = np.zeros_like(opaque_grid)
    if size_x > 2 and size_y > 2 and size_z > 2:
        surrounded[1:-1, 1:-1, 1:-1] = (
            opaque_grid[1:-1, 1:-1, 1:-1]
            & opaque_grid[:-2, 1:-1, 1:-1]
            & opaque_grid[2:, 1:-1, 1:-1]
            & opaque_grid[1:-1, :-2, 1:-1]
            & opaque_grid[1:-1, 2:, 1:-1]
            & opaque_grid[1:-1, 1:-1, :-2]
            & opaque_grid[1:-1, 1:-1, 2:]
        )

    visible_grid = valid_grid & (~surrounded)
    visible_count = int(visible_grid.sum())

    bricks: list[dict[str, Any]] = []
    part_counts: Counter[str] = Counter()
    color_counts: Counter[str] = Counter()

    for ly in range(size_y):
        vis_layer = visible_grid[:, ly, :]
        if not vis_layer.any():
            continue

        xs, zs = np.nonzero(vis_layer)
        layer: dict[tuple[int, int], tuple[str, str, str, float, bool, str]] = {}
        for lx, lz in zip(xs.tolist(), zs.tolist()):
            pid = int(subgrid[lx, ly, lz])
            item = palette_lego[pid]
            if item is None:
                continue
            color_hex, color_name, part_type, height, _is_opaque, short = item
            above_opaque = (ly + 1 < size_y) and bool(opaque_grid[lx, ly + 1, lz])
            has_studs = (part_type != "tile") and (not above_opaque)
            layer[(lx, lz)] = (color_hex, color_name, part_type, height, has_studs, short)

        used: set[tuple[int, int]] = set()
        footprints = FOOTPRINTS_EVEN if (ly % 2 == 0) else FOOTPRINTS_ODD

        for lz in range(size_z):
            for lx in range(size_x):
                if (lx, lz) in used or (lx, lz) not in layer:
                    continue
                color_hex, color_name, part_type, height, has_studs, short = layer[(lx, lz)]
                sig = (color_hex, part_type, height, has_studs)

                chosen_w, chosen_d = 1, 1
                for fw, fd in footprints:
                    if lx + fw > size_x or lz + fd > size_z:
                        continue
                    ok = True
                    for dx in range(fw):
                        for dz in range(fd):
                            pos = (lx + dx, lz + dz)
                            if pos in used or pos not in layer:
                                ok = False
                                break
                            c2, _cn2, p2, h2, hs2, _s2 = layer[pos]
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


INSTRUCTION_SIGN_PREFIXES = (
    "please ",
    "place ",
    "don't ",
    "do not ",
    "staff only",
    "warning",
    "notice",
    "item frame",
    "relinquish",
    "push ",
    "press ",
    "click ",
)


def pick_building_name(
    cluster_idx: int,
    bounds: dict[str, int],
    matched_signs: list[dict[str, Any]],
) -> str:
    """Pick the most descriptive sign text inside/adjacent to the building, else fallback."""
    cx = (bounds["xMin"] + bounds["xMax"]) // 2
    cz = (bounds["zMin"] + bounds["zMax"]) // 2

    candidates: list[tuple[int, int, float, str]] = []
    for s in matched_signs:
        txt = s["text"]
        if len(txt) < 3:
            continue
        alpha_count = sum(ch.isalpha() for ch in txt)
        if alpha_count < 2:
            continue
        low = txt.lower()
        is_instruction = 1 if low.startswith(INSTRUCTION_SIGN_PREFIXES) else 0
        inside = (
            bounds["xMin"] <= s["x"] <= bounds["xMax"]
            and bounds["zMin"] <= s["z"] <= bounds["zMax"]
        )
        dist = ((s["x"] - cx) ** 2 + (s["z"] - cz) ** 2) ** 0.5
        title_score = 0 if inside else 1
        candidates.append((is_instruction, title_score, dist, txt))

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        best = candidates[0][3]
        return best[:60]

    return f"Building #{cluster_idx} ({cx}, {cz})"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan Slateport town, render relief map, and export per-building LEGO blueprints."
    )
    parser.add_argument("--db", type=Path, default=resolve_default_db(), help="Bedrock LevelDB db/")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "viewer" / "public" / "town",
        help="Output directory for town map, manifest.json, and builds/*.json",
    )
    parser.add_argument("--x-min", type=int, default=DEFAULT_X_MIN)
    parser.add_argument("--x-max", type=int, default=DEFAULT_X_MAX)
    parser.add_argument("--z-min", type=int, default=DEFAULT_Z_MIN)
    parser.add_argument("--z-max", type=int, default=DEFAULT_Z_MAX)
    args = parser.parse_args()

    if not args.db.is_dir():
        print(f"ERROR: LevelDB directory not found: {args.db}", file=sys.stderr)
        return 1

    grid, palette, signs, (tx_min, tx_max, tz_min, tz_max) = scan_region(
        args.db, args.x_min, args.x_max, args.z_min, args.z_max
    )

    out_dir: Path = args.out_dir
    builds_dir = out_dir / "builds"
    builds_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale build JSONs
    for old_file in builds_dir.glob("*.json"):
        old_file.unlink()

    map_png = out_dir / "slateport_map.png"
    img_w, img_h = render_town_map(grid, palette, map_png)

    clusters = segment_buildings(grid, palette, tx_min, tz_min)
    clusters = merge_named_regions(clusters, tx_min, tz_min)
    y_min_scan = SCAN_SUB_Y_MIN * 16

    manifest_buildings: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    sign_pad = 3

    for idx, cl in enumerate(clusters, start=1):
        wx_min = tx_min + cl["gxMin"]
        wx_max = tx_min + cl["gxMax"]
        wz_min = tz_min + cl["gzMin"]
        wz_max = tz_min + cl["gzMax"]
        wy_min = y_min_scan + cl["gyMin"]
        wy_max = y_min_scan + cl["gyMax"]

        bounds = {
            "xMin": wx_min,
            "xMax": wx_max,
            "yMin": wy_min,
            "yMax": wy_max,
            "zMin": wz_min,
            "zMax": wz_max,
        }

        matched_signs = [
            s
            for s in signs
            if (wx_min - sign_pad <= s["x"] <= wx_max + sign_pad)
            and (wz_min - sign_pad <= s["z"] <= wz_max + sign_pad)
            and (wy_min - 3 <= s["y"] <= wy_max + 4)
        ]

        name = cl.get("customName") or pick_building_name(idx, bounds, matched_signs)
        base_id = slugify(name)
        bid = base_id
        suffix = 2
        while bid in used_ids:
            bid = f"{base_id}-{suffix}"
            suffix += 1
        used_ids.add(bid)

        subgrid = grid[
            cl["gxMin"] : cl["gxMax"] + 1,
            cl["gyMin"] : cl["gyMax"] + 1,
            cl["gzMin"] : cl["gzMax"] + 1,
        ]
        bricks, stats = pack_subgrid_to_lego(subgrid, palette, wx_min, wy_min, wz_min)
        if not bricks:
            continue

        size_x = wx_max - wx_min + 1
        size_y = wy_max - wy_min + 1
        size_z = wz_max - wz_min + 1

        rel_file = f"town/builds/{bid}.json"
        build_payload = {
            "meta": {
                "id": bid,
                "name": name,
                "origin": {"x": wx_min, "y": wy_min, "z": wz_min},
                "worldBounds": bounds,
                "size": {"x": size_x, "y": size_y, "z": size_z},
                "signs": matched_signs,
                "stats": stats,
            },
            "bricks": bricks,
        }
        (builds_dir / f"{bid}.json").write_text(
            json.dumps(build_payload, separators=(",", ":")), encoding="utf-8"
        )

        top_colors = list(stats["topColors"].keys())[:5]
        manifest_buildings.append(
            {
                "id": bid,
                "name": name,
                "bounds": bounds,
                "center": {
                    "x": round((wx_min + wx_max) / 2, 1),
                    "z": round((wz_min + wz_max) / 2, 1),
                },
                "polygon": cl["polygon"],
                "brickCount": stats["brickCount"],
                "topColors": top_colors,
                "signs": matched_signs,
                "file": rel_file,
            }
        )

    manifest = {
        "townName": "Slateport Upon Bailton",
        "bounds": {
            "xMin": tx_min,
            "xMax": tx_max,
            "zMin": tz_min,
            "zMax": tz_max,
        },
        "image": {
            "path": "town/slateport_map.png",
            "width": img_w,
            "height": img_h,
        },
        "signs": signs,
        "buildings": manifest_buildings,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Concise summary table
    print(f"=== Slateport Upon Bailton Town Export ===")
    print(f"Map bounds: X[{tx_min}..{tx_max}] Z[{tz_min}..{tz_max}] ({img_w}x{img_h} px)")
    print(f"Signs found: {len(signs)} | Buildings exported: {len(manifest_buildings)}")
    print(f"{'#':>3}  {'ID':<28} {'Name':<32} {'Size (WxHxD)':<14} {'Bricks':>7}")
    print("-" * 90)
    for i, b in enumerate(manifest_buildings, start=1):
        bd = b["bounds"]
        sz = f"{bd['xMax']-bd['xMin']+1}x{bd['yMax']-bd['yMin']+1}x{bd['zMax']-bd['zMin']+1}"
        print(f"{i:>3}  {b['id'][:28]:<28} {b['name'][:32]:<32} {sz:<14} {b['brickCount']:>7,}")
    total_files = len(manifest_buildings) + 2  # builds/*.json + manifest.json + slateport_map.png
    print("-" * 90)
    print(f"Total files generated: {total_files} (in {out_dir})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
