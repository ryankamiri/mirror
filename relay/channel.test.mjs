import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import readline from 'node:readline';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';

test('bound channel emits one MCP notification per delivery and rejects invalid IDs', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'mirror-channel-'));
  const launch = randomUUID();
  const session = randomUUID();
  for (const dir of ['channels', 'launches']) fs.mkdirSync(path.join(root, dir));
  fs.writeFileSync(path.join(root, 'launches', `${launch}.json`), JSON.stringify({launch, session}));
  const child = spawn(process.execPath, [path.resolve(import.meta.dirname, '../src/mirror/relay/assets/channel.ts')], {
    env: {...process.env, MIRROR_CHAT_HOME: root, MIRROR_CHAT_LAUNCH_ID: launch,
      MIRROR_CHAT_BIN: process.env.MIRROR_CHAT_BIN || path.resolve(import.meta.dirname, '../.venv/bin/mirror-chat')}, stdio: ['pipe', 'pipe', 'pipe']
  });
  t.after(() => { child.kill('SIGTERM'); fs.rmSync(root, {recursive: true, force: true}); });
  const messages = [];
  let errors = '';
  child.stderr.on('data', b => { errors += b; });
  readline.createInterface({input: child.stdout}).on('line', line => messages.push(JSON.parse(line)));
  child.stdin.write(JSON.stringify({jsonrpc:'2.0', id:1, method:'initialize', params:{
    protocolVersion:'2024-11-05', capabilities:{}, clientInfo:{name:'synthetic-test',version:'1'}
  }}) + '\n');
  const socketPath = path.join(root, 'channels', `${launch.slice(0,12)}.sock`);
  for (let i=0; i<100 && !fs.existsSync(socketPath); i++) await delay(25);
  assert.ok(fs.existsSync(socketPath), errors);
  child.stdin.write(JSON.stringify({jsonrpc:'2.0',method:'notifications/initialized'})+'\n');
  const send = request => new Promise((resolve, reject) => {
    const socket = net.connect(socketPath);
    let result = '';
    socket.on('connect', () => socket.write(JSON.stringify(request)+'\n'));
    socket.on('data', b => { result += b; });
    socket.on('end', () => resolve(JSON.parse(result)));
    socket.on('error', reject);
  });
  const request = {id:randomUUID(),message:'Synthetic handoff: ORCHID-17'};
  assert.equal((await send(request)).state, 'accepted');
  assert.equal((await send(request)).state, 'accepted');
  assert.equal((await send({id:'../../escape',message:'invalid fixture'})).state, 'unknown');
  await delay(50);
  assert.equal(messages.filter(m => m.method==='notifications/claude/channel').length, 1);
  assert.equal(JSON.parse(fs.readFileSync(path.join(root, 'channels', `${session}.json`))).session,
    session);
  assert.ok(messages[0].result.capabilities.experimental['claude/channel']);
});
