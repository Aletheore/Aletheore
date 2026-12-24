/**
 * The TOON envelope is the contract between the MCP server and this extension:
 * a change there must fail here, not surface as `undefined` in the editor.
 */
import assert from 'node:assert/strict';
import * as os from 'node:os';
import { test } from 'node:test';
import { encode } from '@toon-format/toon';
import {
  AletheoreNotFoundError,
  decodeToolText,
  isNoIndexToolError,
  isNoScanToolError,
  McpClient,
  McpClientLike,
  McpClientPool,
  McpToolError,
  McpTransportError,
  NO_INDEX_ERROR_CODE,
  NO_SCAN_ERROR_CODE,
  parseToolError,
} from '../src/mcp';

test('a wrapped result is unwrapped', () => {
  const text = encode({ result: { target: 'src/a.py', callers: [], callees: [] } });
  assert.deepEqual(decodeToolText(text), { target: 'src/a.py', callers: [], callees: [] });
});

test('a bare list round-trips through the envelope', () => {
  const text = encode({ result: ['src/a.py', 'src/b.py'] });
  assert.deepEqual(decodeToolText(text), ['src/a.py', 'src/b.py']);
});

test('a payload without the envelope is returned as-is', () => {
  const text = encode(['src/a.py']);
  assert.deepEqual(decodeToolText(text), ['src/a.py']);
});

test('the shape the server returns for imported_by decodes to a path list', () => {
  // Captured from aletheore 0.15.0: `result[3]: src/aletheore/cli.py,...`
  const text = 'result[3]: src/aletheore/cli.py,src/aletheore/shield/guard_evidence.py,src/aletheore/tool_router.py';
  assert.deepEqual(decodeToolText(text), [
    'src/aletheore/cli.py',
    'src/aletheore/shield/guard_evidence.py',
    'src/aletheore/tool_router.py',
  ]);
});

class FakeClient implements McpClientLike {
  alive = true;
  disposed = 0;
  starts = 0;

  constructor(
    readonly repoPath: string,
    private readonly failStart?: Error,
  ) {}

  async start(): Promise<void> {
    this.starts += 1;
    if (this.failStart) {
      this.alive = false;
      throw this.failStart;
    }
  }

  dispose(): void {
    this.alive = false;
    this.disposed += 1;
  }
}

test('two repositories keep separate live clients in the pool', async () => {
  const created: FakeClient[] = [];
  const pool = new McpClientPool<FakeClient>((repoPath) => {
    const client = new FakeClient(repoPath);
    created.push(client);
    return client;
  });

  const a1 = await pool.get('/ws/repo-a');
  const b1 = await pool.get('/ws/repo-b');
  const a2 = await pool.get('/ws/repo-a');

  assert.equal(created.length, 2);
  assert.equal(a1, a2);
  assert.notEqual(a1, b1);
  assert.equal(a1.alive, true);
  assert.equal(b1.alive, true);
  assert.equal(a1.disposed, 0);
  assert.equal(b1.disposed, 0);
  assert.equal(pool.size, 2);

  // Closing one workspace folder disposes only that repository's server.
  pool.drop('/ws/repo-a');
  assert.equal(a1.disposed, 1);
  assert.equal(b1.alive, true);
  assert.equal(b1.disposed, 0);
  assert.equal(pool.size, 1);

  // Deactivating disposes the remaining clients.
  pool.disposeAll();
  assert.equal(b1.disposed, 1);
  assert.equal(pool.size, 0);
});

test('a failed start drops only that repository client and leaves others alive', async () => {
  const pool = new McpClientPool<FakeClient>((repoPath) =>
    repoPath === '/ws/bad' ? new FakeClient(repoPath, new Error('spawn failed')) : new FakeClient(repoPath),
  );

  const ok = await pool.get('/ws/ok');
  await assert.rejects(() => pool.get('/ws/bad'), /spawn failed/);

  assert.equal(ok.alive, true);
  assert.equal(ok.disposed, 0);
  assert.equal(pool.size, 1);
});

test('concurrent get() calls for the same repository share one starting client', async () => {
  let created = 0;
  let releaseStart!: () => void;
  const gate = new Promise<void>((resolve) => {
    releaseStart = resolve;
  });

  const pool = new McpClientPool<McpClientLike>(() => {
    created += 1;
    let alive = false;
    return {
      get alive() {
        return alive;
      },
      async start() {
        await gate;
        alive = true;
      },
      dispose() {
        alive = false;
      },
    };
  });

  const p1 = pool.get('/ws/repo-a');
  const p2 = pool.get('/ws/repo-a');
  releaseStart();
  const [c1, c2] = await Promise.all([p1, p2]);

  assert.equal(created, 1);
  assert.equal(c1, c2);
  assert.equal(c1.alive, true);
  assert.equal(pool.size, 1);
});

test('a client dropped while it is still starting is not handed out', async () => {
  let releaseStart!: () => void;
  const gate = new Promise<void>((resolve) => {
    releaseStart = resolve;
  });
  const created: McpClientLike[] = [];
  const pool = new McpClientPool<McpClientLike>(() => {
    // A client whose start() finishes after dispose() and comes back alive:
    // only a dispose() after start() completes stops it.
    let alive = false;
    const client: McpClientLike = {
      get alive() {
        return alive;
      },
      async start() {
        await gate;
        alive = true;
      },
      dispose() {
        alive = false;
      },
    };
    created.push(client);
    return client;
  });

  const pending = pool.get('/ws/repo-a');
  pool.drop('/ws/repo-a');
  releaseStart();
  await assert.rejects(() => pending, /disposed while starting/);
  assert.equal(pool.size, 0);
  assert.equal(created[0].alive, false, 'the client that finished starting after the drop is stopped');

  // The next call starts a fresh client instead of reusing the dropped one.
  const next = await pool.get('/ws/repo-a');
  assert.equal(created.length, 2);
  assert.equal(next.alive, true);
});

test('disposeAll while a client is starting does not hand it out', async () => {
  let releaseStart!: () => void;
  const gate = new Promise<void>((resolve) => {
    releaseStart = resolve;
  });
  const pool = new McpClientPool<McpClientLike>(() => ({
    alive: false,
    async start() {
      await gate;
    },
    dispose() {},
  }));

  const pending = pool.get('/ws/repo-a');
  pool.disposeAll();
  releaseStart();
  await assert.rejects(() => pending, /disposed while starting/);
  assert.equal(pool.size, 0);
});

test('no-scan detection uses the server error code and ignores unrelated scan/evidence errors', () => {
  const structured = parseToolError(
    encode({ result: { error: "no evidence found at /repo/.aletheore/air.json", code: NO_SCAN_ERROR_CODE } }),
    'fallback',
  );
  assert.equal(structured.code, NO_SCAN_ERROR_CODE);
  assert.equal(isNoScanToolError(structured), true);

  // Legacy server without structured `code`, matching the exact read_evidence() prefix.
  const legacy = parseToolError(
    encode({ result: { error: "no evidence found at /repo/.aletheore/air.json - ask the user/operator to run 'aletheore scan /repo' first" } }),
    'fallback',
  );
  assert.equal(legacy.code, undefined);
  assert.equal(isNoScanToolError(legacy), true);

  // Unrelated server errors that happen to mention "scan" or "evidence" must NOT match.
  const malformed = parseToolError(
    encode({ result: { error: 'malformed evidence file at /repo/.aletheore/air.json' } }),
    'fallback',
  );
  assert.equal(isNoScanToolError(malformed), false);

  const otherScanError = new McpToolError('scan subprocess failed: permission denied');
  assert.equal(isNoScanToolError(otherScanError), false);

  const otherCode = new McpToolError('no evidence found at /repo/.aletheore/air.json', 'malformed_evidence');
  assert.equal(isNoScanToolError(otherCode), false);

  const transport = new McpTransportError('no evidence found at /repo/.aletheore/air.json');
  assert.equal(isNoScanToolError(transport), false);
});

test('no-index detection uses the server error code and ignores transport errors', () => {
  const structured = parseToolError(
    encode({ result: { error: "no code graph index; ask the user/operator to run 'aletheore scan /repo'", code: NO_INDEX_ERROR_CODE } }),
    'fallback',
  );
  assert.equal(structured.code, NO_INDEX_ERROR_CODE);
  assert.equal(isNoIndexToolError(structured), true);
  assert.equal(isNoScanToolError(structured), false);

  assert.equal(isNoIndexToolError(new McpToolError('other error', NO_SCAN_ERROR_CODE)), false);
  assert.equal(isNoIndexToolError(new McpTransportError('no code graph index')), false);
});

test('McpClient marks itself dead on ENOENT spawn error and rejects pending calls', async () => {
  const client = new McpClient({
    command: 'aletheore-command-that-definitely-does-not-exist-xyz',
    args: ['mcp'],
    repoPath: os.tmpdir(),
    timeoutMs: 2_000,
  });

  await assert.rejects(() => client.start(), AletheoreNotFoundError);
  assert.equal(client.alive, false);
  client.dispose();
});

test('McpClient rejects immediately when stdin is closed instead of waiting for timeout', async () => {
  const script =
    'const readline = require("node:readline");'
    + 'const rl = readline.createInterface({ input: process.stdin });'
    + 'rl.on("line", (line) => {'
    + '  const msg = JSON.parse(line);'
    + '  if (msg.method === "initialize") {'
    + '    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: { protocolVersion: "2025-06-18" } }) + "\\n");'
    + '  }'
    + '});'
    // Outlive a closed stdin, so only the client's own check can reject: a
    // server that exited would reject the call through the 'exit' handler.
    + 'setInterval(() => {}, 1000);';
  const client = new McpClient({
    command: process.execPath,
    args: ['-e', script],
    repoPath: os.tmpdir(),
    timeoutMs: 10_000,
  });

  try {
    await client.start();
    assert.equal(client.alive, true);
    const child = (client as unknown as { child?: { stdin: { destroy: () => void } } }).child;
    child?.stdin.destroy();
    const start = Date.now();
    await assert.rejects(() => client.callTool('aletheore_list'), McpTransportError);
    assert.ok(Date.now() - start < 2_000, 'request should reject immediately when stdin is destroyed');
  } finally {
    client.dispose();
  }
});

test('McpClient marks itself dead when the server process reports an error', async () => {
  const script =
    'require("node:readline").createInterface({ input: process.stdin }).on("line", (line) => {'
    + '  const msg = JSON.parse(line);'
    + '  if (msg.method === "initialize") {'
    + '    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: {} }) + "\\n");'
    + '  }'
    + '});';
  const client = new McpClient({ command: process.execPath, args: ['-e', script], repoPath: os.tmpdir() });

  try {
    await client.start();
    // Node can emit 'error' with no 'exit', for example when a kill fails.
    const child = (client as unknown as { child: { emit: (event: string, error: Error) => void } }).child;
    // The mock never answers a tool call, so this one is still pending.
    const pending = client.callTool('aletheore_list');
    // callTool sends the request after it awaits start().
    await new Promise((resolve) => setImmediate(resolve));
    child.emit('error', new Error('kill failed'));
    // A transport error is what makes the extension drop the client.
    await assert.rejects(pending, McpTransportError);
    assert.equal(client.alive, false);
  } finally {
    client.dispose();
  }
});
