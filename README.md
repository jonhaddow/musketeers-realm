# Musketeers Realm

Interactive town map and 3D LEGO blueprint viewer for a Minecraft Bedrock world (Slateport Upon Bailton).

## Tech stack

- Python 3 + `amulet-nbt`, `leveldb`, `numpy` for reading Bedrock LevelDB world saves and packing voxels into LEGO brick blueprints
- Vite, TypeScript, and Three.js for the interactive 2D town map and 3D instruction-manual viewer (`viewer/`)
- Deployed as static assets on Cloudflare Workers (`musketeers-realm.app.haddow.me`) via Cloudflare Workers Builds

## Running locally

```sh
cd viewer
npm ci
npm run dev
```

To regenerate town map & LEGO blueprint exports from a local Bedrock world copy under `data/`:

```sh
.venv/bin/python scripts/export_town_blueprints.py
```

Checks: `npm run check` (TypeScript) and `npm --prefix viewer run build` (production bundle).
