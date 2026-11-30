# Mirror viewer

Next.js App Router + React frontend for the Python conversation runner. This replaces the static frontend and its Python HTTP server.

## Local development

From the repository root:

```sh
npm --prefix viewer ci
npm --prefix viewer run dev
```

Open http://127.0.0.1:3000. The default local storage adapter reads `../runs` relative to the `viewer` directory. Set `MIRROR_RUNS_DIR` to an absolute path in `viewer/.env.local` to use another folder. The OpenAI key belongs to the Python runner; the viewer does not need it.

Routes:

| URL                 | Purpose                                                        |
| ------------------- | -------------------------------------------------------------- |
| `/`                 | Run index, opens the first available run                       |
| `/runs/<id>`        | A run-specific link that works on direct navigation and reload |
| `/demos`            | Illustrative demo index                                        |
| `/demos/demo-ended` | Multi-step reasoning and a conversation ended by B             |
| `/demos/demo-limit` | End tool disabled and turn-limit ending                        |
| `/api/runs`         | Run summaries                                                  |
| `/api/runs/<id>`    | Raw trace for the selected run                                 |

Local IDs can contain nested directories, such as `/runs/experiment/run.json`. Blob IDs use an explicitly chosen slug or a generated UUID. The UI's Copy link button copies the current route. Localhost links work only on your computer until deployment.

## Production storage

Production now reads from the TailorTom VPS rather than Vercel Blob. See [VPS storage](../storage/README.md) for credentials, deployment, caching, and recovery. Existing share links and Markdown links are unchanged. The legacy Blob adapter remains optional.

## Deploy to Vercel

1. Commit/push the reviewed migration when authorized, then import the GitHub repository into Vercel.
2. Set the Vercel project's **Root Directory** to `viewer`. Use its detected Next.js framework and default build/output settings.
3. Create and connect a **private Vercel Blob store**. The server needs `BLOB_READ_WRITE_TOKEN`. Set `MIRROR_STORAGE=blob` for the deployment.
4. Deploy. Use the resulting production URL as `MIRROR_SITE_URL` in your local upload environment.
5. Set the same Blob token and production URL in the runner’s ignored root `.env`. New runs automatically sync as described below, or upload an existing trace with the manual command.

The Blob store is private at the storage layer. The viewer deliberately provides public, read-only listing and run routes for uploaded traces. Anyone able to access the deployed viewer can read the uploaded conversations and reasoning. The app does not implement visitor accounts or per-run authorization. Use `--no-sync-to-blob` for runs you want to keep on your Mac. No public upload endpoint is provided, and the Blob token must never be a `NEXT_PUBLIC_` variable.

Official references: [Private Blob storage](https://vercel.com/docs/vercel-blob/private-storage), [Blob SDK](https://vercel.com/docs/vercel-blob/using-blob-sdk).

Runs receive descriptive viewer titles by default. Set `title` in YAML or pass `--title "Experiment condition"` to name a run explicitly. Titles are independent of stable share URLs.

When both configured model IDs match, both system prompts explicitly say they are talking to separate instances of themselves. Reasoning settings do not affect this comparison.

## Runner provider keys

Keep credentials in the ignored repository-root `.env`, labeled OAI (`OPENAI_API_KEY`) and ANT (`ANTHROPIC_API_KEY`). Each participant chooses its key independently using `api_key_env`. OpenAI configs use `OPENAI_API_KEY`; the Opus config uses `ANTHROPIC_API_KEY` with `model: anthropic/claude-opus-5-5` and `reasoning_effort: medium`.

Opus 5.5 does not accept temperature, so its config omits it. Signed Anthropic thinking blocks stay in their own participant's request history. They are not relayed to the other participant or exported by the sharing projection.

## Automatic runner sync

The production viewer is https://a-look-in-the-mirror.vercel.app. Its Vercel project deploys the `viewer` directory and reads the private Mirror storage service on the TailorTom VPS.

The Python CLI loads the repository's ignored `.env`. With `MIRROR_STORAGE_URL`, `MIRROR_WRITE_TOKEN`, and `MIRROR_SITE_URL` configured, ordinary `uv run mirror-run -c configs/conversation.yaml` runs automatically upload a filtered trace and print its live `/runs/<id>` link. Each run gets a UUID. Reasoning updates are throttled to five seconds, and final turns and termination flush immediately. Local JSON is always saved first. Upload failures log the exception type and retry on later saves without stopping the conversation.

`sync_to_blob: true` is the default. Disable it per config or use `--no-sync-to-blob`. Without a Blob token, the runner saves locally only. The root `.env` is for the runner; `viewer/.env.local` is for Next.js and the manual sharing command. Both are ignored by Git.

The browser receives no storage token. The deployed API exposes GET routes only, so visitors can read traces but cannot upload, overwrite, or delete them. Writing requires the private token held by your local runner and Vercel server environment.

## Upload a selected trace

Create `viewer/.env.local` with your Blob token and site URL, or provide them through your shell environment:

```dotenv
BLOB_READ_WRITE_TOKEN=your-blob-token
MIRROR_SITE_URL=https://your-project.vercel.app
```

From the repository root, validate the export without uploading:

```sh
npm --prefix viewer run share -- ../runs/gpt-6.1-sol-medium-no-end-2026-11-29.json --id first-conversation --dry-run
```

To use the ignored environment file with the upload command, run from `viewer` (Node loads the file without putting secrets in command arguments):

```sh
cd viewer
node --env-file=.env.local --import tsx scripts/share.ts ../runs/gpt-6.1-sol-medium-no-end-2026-11-29.json --id first-conversation
```

The result is `/runs/first-conversation` on your deployed site. Without `--id`, the command creates a UUID. Existing Blob paths are not overwritten unless `--overwrite` is given. For an active run, add `--watch`; that command updates the same uploaded trace every five seconds when the local file changes. Only that selected file is synced. Ctrl+C stops syncing, not the model runner.

The export keeps final replies, reasoning steps, model names, reasoning settings, turn counts, timing, and end reasons. It omits request histories, provider base URLs, credential configuration, and arbitrary model parameters. The conversation text itself remains included, so choose runs accordingly.

## Agent links

Use **Copy agent link** in the viewer to share a server-rendered Markdown transcript:

`/api/runs/<id>?format=markdown`

The response contains the initial user prompt, both models and reasoning settings, end-tool setting, every final message, and termination status. It requires no JavaScript. Add `&reasoning=1` for recorded reasoning text. Request histories, signed thinking blocks, credential configuration, and raw error details are not exported. The existing JSON endpoint remains available without `format=markdown`.

These are public read links with the same access as the viewer. They do not send anything to another service or start a model conversation. Paste the link into your agent with the question you want answered. Whether a particular agent fetches a link depends on its browsing capabilities.

Demo agent links use `/api/demos?id=<id>&format=markdown`.

## Checks

```sh
npm --prefix viewer run typecheck
npm --prefix viewer test
npm --prefix viewer run build
npm --prefix viewer run start
```

Tests cover local file discovery, traversal/symlink rejection, Blob pagination and fresh reads with a mocked SDK, final-tool decoding, routes, and the sharing projection. The connected private store was verified with an actual upload. Production read routes and rejected write requests are checked during deployment.
