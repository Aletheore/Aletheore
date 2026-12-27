/**
 * Stdio client for `aletheore mcp <repo>`.
 *
 * The server speaks JSON-RPC 2.0 over newline-delimited stdin/stdout and returns
 * every tool result as a TOON string. The TOON envelope is decoded with the
 * format's reference implementation (`@toon-format/toon`) rather than a local
 * parser, so a change to the encoder cannot silently drift from this client.
 */
import { ChildProcessWithoutNullStreams, spawn } from 'node:child_process';
import { createInterface, Interface } from 'node:readline';
import { decode } from '@toon-format/toon';

/** Raised when the executable cannot be started at all (missing CLI). */
export class AletheoreNotFoundError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AletheoreNotFoundError';
  }
}

/** Machine-readable error code the server returns when `.aletheore/air.json` is absent. */
export const NO_SCAN_ERROR_CODE = 'no_scan';

/** Machine-readable error code the server returns when the code graph index is absent or empty. */
export const NO_INDEX_ERROR_CODE = 'no_index';

/** Exact message prefix from `read_evidence()` for servers predating `code: "no_scan"`. */
export const NO_SCAN_ERROR_PREFIX = 'no evidence found at ';

/** Raised when the server answers a tool call with `isError: true`. */
export class McpToolError extends Error {
  readonly code?: string;

  constructor(message: string, code?: string) {
    super(message);
    this.name = 'McpToolError';
    this.code = code;
  }
}

/**
 * Raised when the connection itself failed: the server exited, a request timed
 * out, the pipe broke, or the client was disposed. Unlike a tool-level error,
 * the client is no longer usable after one of these, so callers replace it.
 */
export class McpTransportError extends McpToolError {
  constructor(message: string) {
    super(message);
    this.name = 'McpTransportError';
  }
}

export interface McpClientOptions {
  /** Executable to spawn, e.g. `/repo/.venv/bin/aletheore`. */
  command: string;
  /** Arguments before the repository path, normally `['mcp']`. */
  args: string[];
  /** Repository path passed to the server and used as its cwd. */
  repoPath: string;
  /** Milliseconds before a pending request is rejected. */
  timeoutMs?: number;
}

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}

interface JsonRpcResponse {
  id?: number;
  result?: {
    content?: Array<{ type?: string; text?: string }>;
    isError?: boolean;
    protocolVersion?: string;
    serverInfo?: { name?: string; version?: string };
    tools?: Array<{ name: string }>;
  };
  error?: { code?: number; message?: string };
}

const PROTOCOL_VERSION = '2025-06-18';

/**
 * Decodes a tool result. Every tool returns `{"result": ...}` TOON-encoded; a
 * payload without that envelope is returned as-is so a server change that drops
 * the wrapper does not turn into `undefined`.
 */
export function decodeToolText<T = unknown>(text: string): T {
  const decoded = decode(text) as unknown;
  if (decoded && typeof decoded === 'object' && 'result' in (decoded as Record<string, unknown>)) {
    return (decoded as { result: T }).result;
  }
  return decoded as T;
}

/**
 * Parses an MCP tool error payload. The server encodes failures with the same
 * TOON envelope (`{"result": {"error": ..., "code": ...}}`); plain-text errors
 * pass through unchanged.
 */
export function parseToolError(text: string, fallback: string): McpToolError {
  if (!text) {
    return new McpToolError(fallback);
  }
  try {
    const decoded = decodeToolText<unknown>(text);
    if (decoded && typeof decoded === 'object' && !Array.isArray(decoded)) {
      const record = decoded as { error?: unknown; code?: unknown };
      const message = typeof record.error === 'string' && record.error ? record.error : text;
      const code = typeof record.code === 'string' && record.code ? record.code : undefined;
      return new McpToolError(message, code);
    }
  } catch {
    // Non-TOON error text: keep it as-is.
  }
  return new McpToolError(text);
}

/**
 * True only when the server reported that the repository has no scan yet.
 * Prefers the structured `code: "no_scan"` signal and falls back to the exact
 * `read_evidence()` prefix for older servers, so unrelated errors mentioning
 * "scan" or "evidence" are not misclassified as a missing scan.
 */
export function isNoScanToolError(error: unknown): boolean {
  if (!(error instanceof McpToolError) || error instanceof McpTransportError) {
    return false;
  }
  if (error.code !== undefined) {
    return error.code === NO_SCAN_ERROR_CODE;
  }
  return error.message.startsWith(NO_SCAN_ERROR_PREFIX);
}

/** True when the server reported that the repository has no code graph index yet. */
export function isNoIndexToolError(error: unknown): boolean {
  if (!(error instanceof McpToolError) || error instanceof McpTransportError) {
    return false;
  }
  return error.code === NO_INDEX_ERROR_CODE;
}

export interface McpClientLike {
  readonly alive: boolean;
  start(): Promise<void>;
  dispose(): void;
}

/**
 * Keeps one live MCP client per repository so switching between folders in a
 * multi-root workspace does not dispose another folder's server or interrupt
 * its in-flight requests.
 */
export class McpClientPool<T extends McpClientLike = McpClient> {
  private readonly clients = new Map<string, T>();
  private readonly starting = new Map<string, Promise<T>>();

  constructor(private readonly create: (repoPath: string) => T) {}

  async get(repoPath: string): Promise<T> {
    const inFlight = this.starting.get(repoPath);
    if (inFlight) {
      return inFlight;
    }
    const existing = this.clients.get(repoPath);
    if (existing && existing.alive) {
      await existing.start();
      return existing;
    }
    if (existing) {
      this.drop(repoPath, existing);
    }
    const fresh = this.create(repoPath);
    this.clients.set(repoPath, fresh);
    const startup = fresh
      .start()
      .then(() => {
        // drop() or disposeAll() may have run while the handshake was in
        // flight: that client is disposed, so it must not be handed out.
        if (this.clients.get(repoPath) !== fresh) {
          // dispose() is idempotent; calling it again covers a client whose
          // start() finished after the pool had already disposed it.
          fresh.dispose();
          throw new McpTransportError(`MCP client for ${repoPath} was disposed while starting`);
        }
        return fresh;
      })
      .catch((error) => {
        if (this.clients.get(repoPath) === fresh) {
          this.drop(repoPath, fresh);
        }
        throw error;
      })
      .finally(() => {
        if (this.starting.get(repoPath) === startup) {
          this.starting.delete(repoPath);
        }
      });
    this.starting.set(repoPath, startup);
    return startup;
  }

  /** Drops and disposes one repository's client, optionally only if it matches `expected`. */
  drop(repoPath: string, expected?: T): void {
    const current = this.clients.get(repoPath);
    if (!current || (expected && current !== expected)) {
      return;
    }
    this.clients.delete(repoPath);
    this.starting.delete(repoPath);
    current.dispose();
  }

  /** Disposes every live client (called on extension deactivate). */
  disposeAll(): void {
    for (const client of this.clients.values()) {
      client.dispose();
    }
    this.clients.clear();
    this.starting.clear();
  }

  get size(): number {
    return this.clients.size;
  }
}

export class McpClient {
  private child: ChildProcessWithoutNullStreams | undefined;
  private reader: Interface | undefined;
  private readonly pending = new Map<number, Pending>();
  private nextId = 1;
  private ready: Promise<void> | undefined;
  private closed = false;
  private exited = false;

  constructor(private readonly options: McpClientOptions) {}

  /**
   * Starts the server (once) and completes the MCP handshake. A failed start
   * disposes the client, so a rejected handshake is never reused: the caller
   * builds a new client and tries again.
   */
  async start(): Promise<void> {
    if (!this.ready) {
      this.ready = this.launch().catch((error: unknown) => {
        this.dispose();
        throw error;
      });
    }
    return this.ready;
  }

  /** True while the server process is running and the client was not disposed. */
  get alive(): boolean {
    return Boolean(this.child) && !this.closed && !this.exited;
  }

  /** Calls a tool and returns its decoded `result` payload. */
  async callTool<T = unknown>(name: string, args: Record<string, unknown> = {}): Promise<T> {
    await this.start();
    const response = await this.request('tools/call', { name, arguments: args });
    if (response.error) {
      throw new McpToolError(response.error.message || `MCP error ${response.error.code}`);
    }
    const result = response.result || {};
    const text = result.content?.find((item) => typeof item.text === 'string')?.text ?? '';
    if (result.isError) {
      throw parseToolError(text, `tool ${name} failed`);
    }
    if (!text) {
      return undefined as T;
    }
    return decodeToolText<T>(text);
  }

  /** PID of the running server, for resource sampling; undefined before start. */
  get processId(): number | undefined {
    return this.child?.pid;
  }

  /** Kills the server process. Safe to call more than once. */
  dispose(): void {
    this.closed = true;
    for (const [, pending] of this.pending) {
      clearTimeout(pending.timer);
      pending.reject(new McpTransportError('MCP client disposed'));
    }
    this.pending.clear();
    this.reader?.close();
    this.child?.kill();
    this.child = undefined;
  }

  private async launch(): Promise<void> {
    const child = spawn(this.options.command, [...this.options.args, this.options.repoPath], {
      cwd: this.options.repoPath,
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    this.child = child;
    let started = false;
    child.on('error', (error: NodeJS.ErrnoException) => {
      this.exited = true;
      const missing = error.code === 'ENOENT';
      this.failAll(
        missing
          ? new AletheoreNotFoundError(`aletheore was not found at ${this.options.command}`)
          : started
            ? new McpTransportError(`aletheore mcp process error: ${error.message}`)
            : new Error(`could not start aletheore: ${error.message}`),
      );
    });
    child.on('exit', (code) => {
      this.exited = true;
      if (!this.closed) {
        this.failAll(new McpTransportError(`aletheore mcp exited with code ${code ?? 'unknown'}`));
      }
    });
    // A write to a server that has just exited emits EPIPE on stdin. Without a
    // listener that is an unhandled 'error' event in the extension host; with
    // one, the pending requests are rejected and the client is replaced.
    child.stdin.on('error', (error: NodeJS.ErrnoException) => {
      this.exited = true;
      this.failAll(new McpTransportError(`aletheore mcp pipe closed: ${error.code || error.message}`));
    });
    child.stderr.on('data', () => {
      // The server logs its readiness line and withheld-tool notices here; they
      // are diagnostics, not protocol traffic, and never reach the user as-is.
    });

    this.reader = createInterface({ input: child.stdout });
    this.reader.on('line', (line) => this.onLine(line));

    const init = await this.request('initialize', {
      protocolVersion: PROTOCOL_VERSION,
      capabilities: {},
      clientInfo: { name: 'aletheore-vscode', version: '0.0.1' },
    });
    if (init.error) {
      throw new McpToolError(init.error.message || 'MCP initialize failed');
    }
    started = true;
    this.notify('notifications/initialized');
  }

  private onLine(line: string): void {
    const trimmed = line.trim();
    if (!trimmed) {
      return;
    }
    let message: JsonRpcResponse;
    try {
      message = JSON.parse(trimmed) as JsonRpcResponse;
    } catch {
      return; // not protocol traffic; ignore rather than crash the client
    }
    if (typeof message.id !== 'number') {
      return;
    }
    const pending = this.pending.get(message.id);
    if (!pending) {
      return;
    }
    this.pending.delete(message.id);
    clearTimeout(pending.timer);
    pending.resolve(message);
  }

  private notify(method: string, params?: unknown): void {
    if (this.alive) {
      this.child?.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', method, params })}\n`);
    }
  }

  private request(method: string, params: unknown): Promise<JsonRpcResponse> {
    const id = this.nextId++;
    const timeoutMs = this.options.timeoutMs ?? 120_000;
    return new Promise<JsonRpcResponse>((resolve, reject) => {
      if (!this.alive || !this.child || this.child.stdin.destroyed || this.child.stdin.writableEnded) {
        reject(new McpTransportError('aletheore mcp is not running'));
        return;
      }
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new McpTransportError(`${method} timed out after ${timeoutMs} ms`));
      }, timeoutMs);
      this.pending.set(id, { resolve: resolve as (value: unknown) => void, reject, timer });
      try {
        this.child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id, method, params })}\n`);
      } catch (error) {
        this.pending.delete(id);
        clearTimeout(timer);
        reject(
          new McpTransportError(
            `aletheore mcp write failed: ${error instanceof Error ? error.message : String(error)}`,
          ),
        );
      }
    });
  }

  private failAll(error: Error): void {
    for (const [, pending] of this.pending) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    this.pending.clear();
  }
}
