import http from 'node:http';
import { createHash, timingSafeEqual, randomUUID } from 'node:crypto';
import { mkdir, readdir, readFile, writeFile, rename } from 'node:fs/promises';
import path from 'node:path';

const root = process.env.MIRROR_DATA_DIR || '/data';
const readToken = process.env.MIRROR_READ_TOKEN;
const writeToken = process.env.MIRROR_WRITE_TOKEN;
if (!readToken || !writeToken || readToken === writeToken) throw new Error('Distinct read/write tokens required');
const directory = path.join(root, 'runs');
await mkdir(directory, { recursive: true });
const entries = new Map();
const validId = (id) => /^[A-Za-z0-9][A-Za-z0-9._-]{0,159}$/.test(id);
function validate(trace) {
  if (!trace || !Array.isArray(trace.turns) || trace.config?.agents?.length !== 2 ||
      !trace.config.agents.every(a => typeof a.name === 'string' && typeof a.model === 'string') ||
      typeof trace.status !== 'string') throw new Error('Invalid trace');
  return trace;
}
function entry(id, trace) {
  const body = JSON.stringify(trace);
  return { body, etag: '"' + createHash('sha256').update(body).digest('hex') + '"',
    summary: { id, title: trace.title || id, status: trace.status, turns: trace.turns.length,
      agents: trace.config.agents, started_at: trace.started_at } };
}
for (const name of await readdir(directory)) {
  if (!name.endsWith('.json')) continue;
  const id = name.slice(0, -5);
  if (validId(id)) entries.set(id, entry(id, validate(JSON.parse(await readFile(path.join(directory, name), 'utf8')))));
}
function matches(header, token) {
  const supplied = Buffer.from(header || '');
  const expected = Buffer.from('Bearer ' + token);
  return supplied.length === expected.length && timingSafeEqual(supplied, expected);
}
const server = http.createServer(async (request, response) => {
  const send = (status, data, headers = {}) => {
    response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff', ...headers });
    response.end(typeof data === 'string' ? data : JSON.stringify(data));
  };
  try {
    const url = new URL(request.url, 'http://localhost');
    if (url.pathname === '/health' && request.method === 'GET') return send(200, { ok: true });
    const writing = request.method === 'PUT';
    if (!['GET', 'PUT'].includes(request.method)) return send(405, { error: 'Method not allowed' });
    const authorized = matches(request.headers.authorization, writeToken) ||
      (!writing && matches(request.headers.authorization, readToken));
    if (!authorized) return send(401, { error: 'Unauthorized' });
    if (url.pathname === '/runs' && !writing) {
      const runs = [...entries.values()].map(e => e.summary)
        .sort((a, b) => (b.started_at || '').localeCompare(a.started_at || ''));
      return send(200, { runs, unreadable: [], storage: 'vps' }, { 'Cache-Control': 'private, max-age=30' });
    }
    const id = decodeURIComponent(url.pathname.slice('/runs/'.length));
    if (!url.pathname.startsWith('/runs/') || !validId(id)) return send(404, { error: 'Trace not found' });
    if (writing) {
      const chunks = [];
      let size = 0;
      for await (const chunk of request) {
        size += chunk.length;
        if (size > 8 * 1024 * 1024) return send(413, { error: 'Trace too large' });
        chunks.push(chunk);
      }
      let value;
      try { value = entry(id, validate(JSON.parse(Buffer.concat(chunks).toString()))); }
      catch { return send(400, { error: 'Invalid trace' }); }
      const file = path.join(directory, id + '.json');
      const temporary = file + '.' + randomUUID() + '.tmp';
      await writeFile(temporary, value.body, { mode: 0o600 });
      await rename(temporary, file);
      entries.set(id, value);
      return send(200, { id, stored: true });
    }
    const value = entries.get(id);
    if (!value) return send(404, { error: 'Trace not found' });
    if (request.headers['if-none-match'] === value.etag) return send(304, '', { ETag: value.etag });
    return send(200, value.body, { ETag: value.etag, 'Cache-Control': 'private, max-age=15' });
  } catch {
    if (!response.headersSent) send(500, { error: 'Storage request failed' });
  }
});
server.requestTimeout = 30000;
server.listen(Number(process.env.PORT || 8787), '0.0.0.0', () => console.log('Mirror storage ready ' + server.address().port));
