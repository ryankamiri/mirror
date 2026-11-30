import { readFile, readdir, realpath, stat } from "node:fs/promises";
import path from "node:path";
import { get, list } from "@vercel/blob";
import { summary, validateTrace, type Trace } from "./trace";

export function storageMode() {
  const mode =
    process.env.MIRROR_STORAGE || (process.env.VERCEL ? "blob" : "local");
  if (mode !== "local" && mode !== "blob" && mode !== "vps")
    throw new Error("MIRROR_STORAGE must be local, blob, or vps");
  if (process.env.VERCEL && mode === "local")
    throw new Error("Local trace storage is unavailable on Vercel");
  if (mode === "blob" && !process.env.BLOB_READ_WRITE_TOKEN)
    throw new Error("Configure BLOB_READ_WRITE_TOKEN for shared traces");
  if (mode === "vps" && (!process.env.MIRROR_STORAGE_URL || !process.env.MIRROR_READ_TOKEN))
    throw new StorageUnavailableError();
  return mode;
}
export class TraceNotFoundError extends Error {}
export class StorageUnavailableError extends Error {
  constructor() { super("Trace storage is unavailable. Stored conversations have not been deleted."); }
}

async function readVps(resource: string) {
  const base = process.env.MIRROR_STORAGE_URL!.replace(/\/$/, "");
  if (!base.startsWith("https://")) throw new StorageUnavailableError();
  try {
    const response = await fetch(`${base}/${resource}`, {
      headers: { Authorization: `Bearer ${process.env.MIRROR_READ_TOKEN}` },
      cache: "force-cache",
      next: { revalidate: 30 },
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 404) throw new TraceNotFoundError();
    if (!response.ok) throw new StorageUnavailableError();
    return await response.json();
  } catch (error) {
    if (error instanceof TraceNotFoundError) throw error;
    throw new StorageUnavailableError();
  }
}
function validId(id: string) {
  if (
    !id ||
    id
      .split("/")
      .some(
        (s) =>
          !s || s === "." || s === ".." || s.includes("\\") || s.includes("\0"),
      )
  )
    throw new Error("Invalid trace id");
}
export async function readLocal(root: string, id: string): Promise<Trace> {
  validId(id);
  const base = await realpath(root);
  const file = await realpath(path.resolve(base, id));
  const relative = path.relative(base, file);
  if (
    relative.startsWith("..") ||
    path.isAbsolute(relative) ||
    !file.endsWith(".json")
  )
    throw new Error("Invalid trace path");
  return validateTrace(JSON.parse(await readFile(file, "utf8")));
}
export async function listLocal(root: string) {
  const entries: { id: string; modified: number }[] = [];
  async function walk(dir: string) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) await walk(file);
      else if (entry.name.endsWith(".json"))
        entries.push({
          id: path.relative(root, file).split(path.sep).join("/"),
          modified: (await stat(file)).mtimeMs,
        });
    }
  }
  try {
    await walk(root);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
  entries.sort((a, b) => b.modified - a.modified);
  const runs = [],
    unreadable: string[] = [];
  for (const { id } of entries) {
    try {
      runs.push(summary(id, await readLocal(root, id)));
    } catch {
      unreadable.push(id);
    }
  }
  return { runs, unreadable, storage: "local" };
}
const localRoot = () =>
  path.resolve(
    /* turbopackIgnore: true */ process.env.MIRROR_RUNS_DIR ||
      path.join(process.cwd(), "../runs"),
  );
export async function readRun(id: string): Promise<Trace> {
  validId(id);
  const mode = storageMode();
  if (mode === "local") {
    try { return await readLocal(localRoot(), id); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") throw new TraceNotFoundError();
      throw error;
    }
  }
  if (mode === "vps") return validateTrace(await readVps(`runs/${encodeURIComponent(id)}`));
  let result;
  try {
    result = await get(`runs/${id}.json`, { access: "private", useCache: true });
  } catch { throw new StorageUnavailableError(); }
  if (!result) throw new TraceNotFoundError();
  if (result.statusCode !== 200) throw new StorageUnavailableError();
  return validateTrace(JSON.parse(await new Response(result.stream).text()));
}
export async function listRuns() {
  const mode = storageMode();
  if (mode === "local") return listLocal(localRoot());
  if (mode === "vps") {
    const data = await readVps("runs");
    if (!Array.isArray(data.runs)) throw new StorageUnavailableError();
    return { runs: data.runs, unreadable: [], storage: "vps" };
  }
  const runs = [],
    unreadable: string[] = [];
  let cursor: string | undefined;
  do {
    const page = await list({ prefix: "runs/", cursor, limit: 1000 });
    for (const blob of page.blobs) {
      if (!blob.pathname.endsWith(".json")) continue;
      const id = blob.pathname.slice(5, -5);
      try {
        runs.push(summary(id, await readRun(id)));
      } catch (error) {
        if (error instanceof StorageUnavailableError) throw error;
        unreadable.push(id);
      }
    }
    cursor = page.hasMore ? page.cursor : undefined;
  } while (cursor);
  runs.sort((a, b) => (b.started_at || "").localeCompare(a.started_at || ""));
  return { runs, unreadable, storage: "blob" };
}
