# Musketeers Realm

Static Vite + Three.js viewer (`viewer/`) with Python Bedrock LevelDB export scripts (`scripts/`). Deployed on Cloudflare Workers as static assets (`wrangler.jsonc`, no D1 or auth).

## Repo specifics

- World save data lives in `data/` (git-ignored, local only). Exported assets live in `viewer/public/` and are committed so Cloudflare Workers Builds can bundle `viewer/dist` without needing the world save.
- Python venv is `.venv/` (git-ignored) with `amulet-nbt`, `leveldb`, and `numpy`.
- Checks: `npm run check` and `npm --prefix viewer run build`.
- Deploy: Cloudflare Workers Builds runs `npm run build` then `npm run deploy:ci` on push to `main`.
