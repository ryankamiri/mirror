import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { execFileSync } from 'node:child_process';

function environment(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`Missing ${name}; use mirror-chat launch claude-code`);
  return value;
}
type Receipt = {state: 'accepted' | 'unknown', reason?: string};
type Request = {id?: unknown, message?: unknown};
type Registration = {session: string, launch: string, pid: number, socket: string, cwd: string};
const root = environment('MIRROR_CHAT_HOME');
const launch = environment('MIRROR_CHAT_LAUNCH_ID');
const binary = environment('MIRROR_CHAT_BIN');
const socketPath = path.join(root, 'channels', `${launch.slice(0, 12)}.sock`);
if (Buffer.byteLength(socketPath) > 103) throw new Error('MIRROR_CHAT_HOME is too long for Unix sockets');

const mcp = new Server({ name: 'mirror', version: '0.2.0' }, {
  capabilities: { experimental: { 'claude/channel': {} } },
  instructions: 'Mirror delivers attributed handoffs into this existing session. Read the '
    + 'mirror-agent-relay skill, claim the event with mirror-chat receive, then work. '
    + 'Use normal Bash commands for outgoing actions. No custom reply tool is needed.'
});
await mcp.connect(new StdioServerTransport());

let session: string | undefined;
const server = net.createServer(client => {
  let buffer = '';
  client.setEncoding('utf8');
  client.setTimeout(10_000, () => client.destroy());
  client.on('error', () => {});
  client.on('data', async chunk => {
    buffer += chunk.toString();
    if (Buffer.byteLength(buffer) > 65536) { client.destroy(); return; }
    if (!buffer.includes('\n')) return;
    client.pause();
    try {
      const request = JSON.parse(buffer.slice(0, buffer.indexOf('\n'))) as Request;
      if (!session || typeof request.id !== 'string' || !/^[0-9a-f-]{36}$/i.test(request.id)
          || typeof request.message !== 'string') {
        throw new Error('Invalid or unbound channel request');
      }
      // Persist the attempt BEFORE notification. After a crash, never silently resend it.
      const receiptPath = path.join(root, 'channels', `receipt-${request.id}.json`);
      if (fs.existsSync(receiptPath)) {
        client.end(JSON.stringify(JSON.parse(fs.readFileSync(receiptPath, 'utf8'))) + '\n'); return;
      }
      fs.writeFileSync(receiptPath, JSON.stringify({state: 'unknown'}), {mode: 0o600, flag: 'wx'});
      execFileSync(binary, ['--home', root, 'hook'], {
        input: JSON.stringify({ session_id: session, hook_event_name: 'ChannelMessage' }),
        env: process.env, timeout: 10000
      });
      await mcp.notification({ method: 'notifications/claude/channel', params: {
        content: request.message, meta: { event_id: request.id, discussion_transport: 'mirror' }
      }});
      const receipt: Receipt = {state: 'accepted'};
      fs.writeFileSync(receiptPath, JSON.stringify(receipt), {mode: 0o600});
      client.end(JSON.stringify(receipt) + '\n');
    } catch (error) {
      client.end(JSON.stringify({state: 'unknown', reason: String(error)}) + '\n');
    }
  });
});

const register = () => {
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'launches', `${launch}.json`), 'utf8')) as Registration;
    if (manifest.launch !== launch) throw new Error('Launch identity mismatch');
    if (!/^[0-9a-f-]{36}$/i.test(manifest.session || '')) throw new Error('Invalid session ID');
    const registration = path.join(root, 'channels', `${manifest.session}.json`);
    if (fs.existsSync(registration)) {
      const previous = JSON.parse(fs.readFileSync(registration, 'utf8')) as Registration;
      if (previous.launch !== launch) {
        let active = false;
        try { process.kill(previous.pid, 0); active = true; } catch {}
        if (active) throw new Error('This session already has a live channel; refusing duplicate binding');
      }
    }
    if (session && session !== manifest.session) {
      const previous = path.join(root, 'channels', `${session}.json`);
      try { fs.unlinkSync(previous); } catch {}
    }
    session = manifest.session;
    fs.writeFileSync(registration + '.tmp', JSON.stringify({session, launch,
      pid: process.pid, socket: socketPath, cwd: manifest.cwd}), {mode: 0o600});
    fs.renameSync(registration + '.tmp', registration);
  } catch (error) {
    if (!(error instanceof Error && 'code' in error && error.code === 'ENOENT')) console.error('Mirror registration:', String(error));
  }
};
server.listen(socketPath, () => { fs.chmodSync(socketPath, 0o600); register(); });
const timer = setInterval(register, 1000);
const stop = () => {
  clearInterval(timer);
  server.close();
  try { fs.unlinkSync(socketPath); } catch {}
  process.exit(0);
};
process.stdin.on('end', stop);
process.on('SIGTERM', stop);
process.on('SIGINT', stop);
