import { readFile, stat } from "node:fs/promises";
import { parseArgs } from "node:util";
import { randomUUID } from "node:crypto";
import { put } from "@vercel/blob";
import { sharedTrace } from "../lib/trace";

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    id: { type: "string" },
    overwrite: { type: "boolean", default: false },
    watch: { type: "boolean", default: false },
    "dry-run": { type: "boolean", default: false },
  },
});
const file = positionals[0];
if (!file || positionals.length !== 1)
  throw new Error(
    "Usage: npm run share -- <trace.json> [--id <id>] [--overwrite] [--watch] [--dry-run]",
  );
const id = values.id || randomUUID();
if (!/^[a-zA-Z0-9_-]+$/.test(id))
  throw new Error("Use letters, numbers, underscores, or hyphens for --id");
if (!values["dry-run"] && !process.env.BLOB_READ_WRITE_TOKEN)
  throw new Error(
    "Set BLOB_READ_WRITE_TOKEN in your local environment before uploading.",
  );
const site = process.env.MIRROR_SITE_URL?.replace(/\/$/, "") || "";
let uploaded = false,
  modified = -1;
async function upload() {
  const current = (await stat(file)).mtimeMs;
  if (current === modified) return;
  const data = sharedTrace(JSON.parse(await readFile(file, "utf8")));
  if (values["dry-run"]) {
    console.log(
      JSON.stringify(
        {
          id,
          path: `runs/${id}.json`,
          status: data.status,
          turns: data.turns.length,
          link: `${site}/runs/${id}`,
          uploaded: false,
        },
        null,
        2,
      ),
    );
    return;
  }
  await put(`runs/${id}.json`, JSON.stringify(data), {
    access: "private",
    addRandomSuffix: false,
    allowOverwrite: uploaded || values.overwrite,
    contentType: "application/json",
    cacheControlMaxAge: 60,
  });
  modified = current;
  uploaded = true;
  console.log(`Shared ${data.turns.length} turns: ${site}/runs/${id}`);
}
await upload();
if (values.watch && !values["dry-run"]) {
  console.log("Watching this trace for changes. Press Ctrl+C to stop syncing.");
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, 5000));
    try {
      await upload();
    } catch {
      console.error(
        "Could not sync the latest trace; retrying after the next interval.",
      );
    }
  }
}
