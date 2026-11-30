# Mirror VPS storage

Production origin: `https://api.tailortom.org/mirror-storage` on `ssh tailortom`.

The Vercel viewer keeps its existing URL and run IDs. Set `MIRROR_STORAGE=vps`, `MIRROR_STORAGE_URL`, and `MIRROR_READ_TOKEN` in Vercel. Never give Vercel the write token. The local runner additionally uses `MIRROR_WRITE_TOKEN` in its ignored root `.env` and prefers the VPS when both endpoint and write token are present. Existing `sync_to_blob` / `--no-sync-to-blob` settings control remote publication for either backend.

The standalone Node service lives at `/opt/mirror-storage`, runs as Docker container `mirror-storage` on the existing `tailortom_tailortom` network, and has no public host port. Its data directory is a persistent host bind mount. Caddy handles HTTPS and strips `/mirror-storage` before proxying to port 8787. The previous Caddy configuration is backed up at `/opt/mirror-storage/Caddyfile.before-mirror`. Preserve the Mirror route when deploying changes to TailorTom's Caddyfile.

- `GET /health`: health status, no credentials.
- `GET /runs`: summary index, read or write token.
- `GET /runs/<id>`: JSON trace with ETag support, read or write token.
- `PUT /runs/<id>`: atomic JSON replacement, write token only, 8 MiB maximum.

Tokens are independent and sent in the Authorization header over HTTPS. The origin is not publicly readable. The viewer's public read routes remain the intended sharing surface. There is no public upload route in Vercel.

The origin loads its summary index once at startup and updates it on writes, so listing never downloads every trace. Vercel caches origin fetches for 30 seconds. The browser loads the run list on navigation/refresh and polls only pending/running selected conversations at 15-second intervals. Completed conversations and failures stop polling. Storage outages return 503 instead of appearing as missing or corrupt files.

Seven shared runs were restored from filtered local exports. Previously deleted runs were excluded. Local raw JSON files remain the recovery source; future runs also save locally before uploading.

Deploy service updates by copying `server.mjs` and `compose.yaml` to `/opt/mirror-storage` and running `docker compose up -d --force-recreate` there. Keep the ignored `.env` and `data` directory in place. Back up that directory separately before changing the host. Changes made directly to data files require restarting the service to rebuild its in-memory index.

Run tests with `node --test storage/server.test.mjs`.
