// Minimal JSON-only py-runtime v2 client. No command name is taken from the workflow.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';

function frame(message) {
  const json = Buffer.from(JSON.stringify(message));
  const sizes = Buffer.alloc(8);
  sizes.writeUInt32BE(4 + json.length);
  sizes.writeUInt32BE(json.length, 4);
  return Buffer.concat([sizes, json]);
}

async function* messages(stream) {
  let buf = Buffer.alloc(0);
  for await (const chunk of stream) {
    buf = Buffer.concat([buf, chunk]);
    while (buf.length >= 4) {
      const size = buf.readUInt32BE();
      if (size < 4 || size > 1024 * 1024) throw new Error('Invalid runtime frame size');
      if (buf.length < 4 + size) break;
      if (buf.readUInt32BE(4) !== size - 4) throw new Error('Expected a JSON-only frame');
      const msg = JSON.parse(buf.toString('utf8', 8, size + 4));
      if (msg.raw) throw new Error('Unexpected raw payload');
      buf = buf.subarray(size + 4);
      yield msg;
    }
  }
  throw new Error('runtime exited before replying');
}

export async function withDragRuntime(file, run) {
  const exe = path.resolve(file);
  if (path.basename(exe).toLowerCase() !== 'runtime.exe') throw new Error('Expected a trusted runtime.exe path');
  const child = spawn(exe, [], { cwd: path.dirname(exe), windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'] });
  const closed = new Promise(resolve => child.once('close', resolve));
  const input = messages(child.stdout);
  child.stdin.on('error', err => child.stdout.destroy(err));
  const receive = async () => {
    const timer = setTimeout(() => child.stdout.destroy(new Error('runtime reply timed out')), 30000);
    try { return (await input.next()).value; } finally { clearTimeout(timer); }
  };
  let result;
  try {
    await once(child, 'spawn');
    const hello = await receive();
    if (hello.type !== 'hello' || hello.protocol !== 2 || !Array.isArray(hello.commands) || !hello.commands.includes('desktop.drag')) {
      throw new Error('runtime must advertise desktop.drag on protocol v2');
    }
    child.stdin.write(frame({ type: 'ready', protocol: 2, app: { name: 'native-workflow', version: '0.9.0' } }));
    let seq = 0;
    const drag = async value => {
      const id = ++seq;
      child.stdin.write(frame({ type: 'request', id, cmd: 'desktop.drag', window: 'main', value }));
      const msg = await receive();
      if (msg.id !== id || !['response', 'error'].includes(msg.type)) throw new Error('Unexpected desktop.drag response');
      if (msg.type === 'error') throw new Error(`${msg.code}: ${msg.message}`);
      return msg.value;
    };
    result = await run(drag, { protocol: hello.protocol, sdk: hello.sdk, command: 'desktop.drag' });
  } finally {
    child.stdin.end(frame({ type: 'shutdown', timeoutMs: 3000 }));
    const timer = setTimeout(() => child.kill(), 5000);
    const code = await closed;
    clearTimeout(timer);
    if (result && code !== 0) throw new Error(`runtime exited with code ${code}`);
  }
  return result;
}
