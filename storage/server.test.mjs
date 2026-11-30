import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

test('storage persists runs, indexes summaries, restricts writes and supports conditional reads', async () => {
  const directory = await mkdtemp(path.join(tmpdir(), 'mirror-storage-'));
  const child = spawn(process.execPath, [new URL('./server.mjs', import.meta.url).pathname], {
    env: { ...process.env, PORT: '0', MIRROR_DATA_DIR: directory, MIRROR_READ_TOKEN: 'read-test', MIRROR_WRITE_TOKEN: 'write-test' },
  });
  try {
    const [data] = await once(child.stdout, 'data');
    const port = String(data).match(/ready (\d+)/)[1];
    const base = `http://127.0.0.1:${port}`;
    const read = { Authorization: 'Bearer read-test' };
    const write = { Authorization: 'Bearer write-test', 'Content-Type': 'application/json' };
    const trace = JSON.parse(await readFile(new URL('../viewer/data/demos.json', import.meta.url)))[0];
    assert.equal((await fetch(base + '/runs')).status, 401);
    assert.equal((await fetch(base + '/runs/example', { method: 'PUT', headers: read, body: JSON.stringify(trace) })).status, 401);
    assert.equal((await fetch(base + '/runs/example', { method: 'PUT', headers: write, body: '{}' })).status, 400);
    assert.equal((await fetch(base + '/runs/example', { method: 'PUT', headers: write, body: JSON.stringify(trace) })).status, 200);
    const listing = await (await fetch(base + '/runs', { headers: read })).json();
    assert.equal(listing.runs.length, 1);
    assert.equal(listing.runs[0].title, trace.title);
    assert.equal(listing.runs[0].turns, trace.turns.length);
    const response = await fetch(base + '/runs/example', { headers: read });
    assert.deepEqual(await response.json(), trace);
    assert.equal((await fetch(base + '/runs/example', { headers: { ...read, 'If-None-Match': response.headers.get('etag') } })).status, 304);
    assert.equal((await fetch(base + '/runs/missing', { headers: read })).status, 404);
    assert.equal((await fetch(base + '/runs/example', { method: 'DELETE', headers: write })).status, 405);
    assert.deepEqual(JSON.parse(await readFile(path.join(directory, 'runs/example.json'))), trace);
  } finally {
    child.kill('SIGTERM');
    await once(child, 'exit');
    await rm(directory, { recursive: true, force: true });
  }
});
