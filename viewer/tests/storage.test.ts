import { mkdtemp, mkdir, writeFile, symlink, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, it, expect, vi, afterEach } from "vitest";
vi.mock("@vercel/blob", () => ({ get: vi.fn(), list: vi.fn() }));
import { get, list } from "@vercel/blob";
import {
  readLocal,
  listLocal,
  readRun,
  listRuns,
  storageMode,
} from "../lib/storage";
import demos from "../data/demos.json";
afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("local storage", () => {
  it("reads nested files, notices updates, and rejects traversal and external symlinks", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "mirror-"));
    try {
      await mkdir(path.join(root, "nested"));
      await writeFile(
        path.join(root, "nested/run.json"),
        JSON.stringify(demos[0]),
      );
      await writeFile(path.join(root, "invalid.json"), "{");
      await writeFile(
        path.join(root, "null-config.json"),
        '{"config":null,"turns":[]}',
      );
      await symlink("/etc/passwd", path.join(root, "outside.json"));
      const result = await listLocal(root);
      expect(result.runs.map((r) => r.id)).toEqual(["nested/run.json"]);
      expect(result.unreadable.sort()).toEqual([
        "invalid.json",
        "null-config.json",
        "outside.json",
      ]);
      expect((await readLocal(root, "nested/run.json")).turns).toHaveLength(4);
      await writeFile(
        path.join(root, "nested/run.json"),
        JSON.stringify(demos[1]),
      );
      expect((await readLocal(root, "nested/run.json")).turns).toHaveLength(2);
      await expect(readLocal(root, "../elsewhere.json")).rejects.toThrow();
      await expect(readLocal(root, "outside.json")).rejects.toThrow();
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  });
});
describe("private Blob storage", () => {
  it("reports blocked storage instead of silently treating it as corrupt JSON", async () => {
    vi.stubEnv("MIRROR_STORAGE", "blob");
    vi.stubEnv("BLOB_READ_WRITE_TOKEN", "test-token");
    vi.mocked(list).mockResolvedValue({ blobs: [{ pathname: "runs/test.json" }], hasMore: false } as any);
    vi.mocked(get).mockRejectedValue(new Error("403 store blocked"));
    await expect(listRuns()).rejects.toThrow("storage is unavailable");
  });
  it("uses cached authenticated reads and paginates listings", async () => {
    vi.stubEnv("MIRROR_STORAGE", "blob");
    vi.stubEnv("BLOB_READ_WRITE_TOKEN", "test-only-token");
    vi.mocked(list)
      .mockResolvedValueOnce({
        blobs: [{ pathname: "runs/first.json" }],
        hasMore: true,
        cursor: "next",
      } as any)
      .mockResolvedValueOnce({
        blobs: [{ pathname: "runs/second.json" }],
        hasMore: false,
      } as any);
    vi.mocked(get).mockImplementation(
      async () =>
        ({
          statusCode: 200,
          stream: new Response(JSON.stringify(demos[0])).body,
        }) as any,
    );
    const result = await listRuns();
    expect(result.runs).toHaveLength(2);
    expect(list).toHaveBeenLastCalledWith({
      prefix: "runs/",
      cursor: "next",
      limit: 1000,
    });
    expect(get).toHaveBeenCalledWith("runs/first.json", {
      access: "private",
      useCache: true,
    });
    await expect(readRun("../hidden")).rejects.toThrow("Invalid trace id");
  });
  it("fails clearly when credentials are missing", () => {
    vi.stubEnv("MIRROR_STORAGE", "blob");
    vi.stubEnv("BLOB_READ_WRITE_TOKEN", "");
    expect(() => storageMode()).toThrow("BLOB_READ_WRITE_TOKEN");
  });
  it("does not fall back to the local filesystem on Vercel", () => {
    vi.stubEnv("VERCEL", "1");
    vi.stubEnv("MIRROR_STORAGE", "local");
    expect(() => storageMode()).toThrow("unavailable on Vercel");
  });
});

describe("VPS storage", () => {
  it("uses a cached read-only index instead of fetching every trace", async () => {
    vi.stubEnv("MIRROR_STORAGE", "vps");
    vi.stubEnv("MIRROR_STORAGE_URL", "https://storage.example/mirror-storage");
    vi.stubEnv("MIRROR_READ_TOKEN", "read-only-test");
    const fetcher = vi.fn().mockResolvedValue(Response.json({ runs: [{ id: "one" }], unreadable: [] }));
    vi.stubGlobal("fetch", fetcher);
    const result = await listRuns();
    expect(result.storage).toBe("vps");
    expect(result.runs).toHaveLength(1);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenCalledWith("https://storage.example/mirror-storage/runs", expect.objectContaining({
      headers: { Authorization: "Bearer read-only-test" }, cache: "force-cache", next: { revalidate: 30 },
    }));
  });
  it("distinguishes missing traces from unavailable storage", async () => {
    vi.stubEnv("MIRROR_STORAGE", "vps");
    vi.stubEnv("MIRROR_STORAGE_URL", "https://storage.example");
    vi.stubEnv("MIRROR_READ_TOKEN", "read-only-test");
    const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", fetcher);
    await expect(readRun("missing")).rejects.toBeInstanceOf((await import("../lib/storage")).TraceNotFoundError);
    await expect(readRun("blocked")).rejects.toThrow("storage is unavailable");
  });
});
