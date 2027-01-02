// Crash reports for this site: the error type, where in the site's code it happened, and which page. No visitor data:
// no address lookup, cookies, page query, browser identifier or anything typed. Written by hand because it needs far
// less than Sentry's SDK, and that would add its weight to every visit.

const MAX_PER_PAGE_VIEW = 3;
// Worded by the JavaScript engine. Any other message may quote text, such as a question typed into the chat.
const ENGINE_WORDED = new Set(["TypeError", "ReferenceError", "RangeError"]);

type Frame = { function: string; filename: string; lineno: number; colno: number };
export type CrashContext = { side: "browser" | "server"; path: string; release?: string };

/** Frames, oldest first as Sentry wants them. Files keep only the part from /_next/ or their own name. */
export function parseFrames(stack = ""): Frame[] {
  const frames: Frame[] = [];
  for (const line of stack.split("\n")) {
    // "at fn (file:1:2)" in Chrome and Node, "fn@file:1:2" in Firefox and Safari.
    const m = /^\s*at (?:(.+?) \()?(.+?):(\d+):(\d+)\)?$/.exec(line) ?? /^(.*?)@(.+?):(\d+):(\d+)$/.exec(line);
    if (!m) continue;
    const file = m[2].split(/[?#]/)[0];
    const next = file.indexOf("/_next/");
    frames.push({
      function: m[1] || "?",
      filename: next >= 0 ? file.slice(next) : (file.split(/[\\/]/).pop() ?? "?"),
      lineno: Number(m[3]),
      colno: Number(m[4]),
    });
  }
  return frames.reverse();
}

export function buildEvent(error: Error, ctx: CrashContext) {
  return {
    event_id: crypto.randomUUID().replace(/-/g, ""),
    timestamp: Date.now() / 1000,
    platform: ctx.side === "browser" ? "javascript" : "node",
    level: "error",
    environment: "production",
    ...(ctx.release ? { release: `aletheore-site@${ctx.release}` } : {}),
    transaction: ctx.path.split(/[?#]/)[0],
    tags: { side: ctx.side },
    sdk: { name: "aletheore.site", version: "1" },
    // Without an address of its own, Sentry looks up a city from the sender's. This one has no location.
    user: { ip_address: "127.0.0.1" },
    exception: {
      values: [
        {
          type: error.name,
          value: ENGINE_WORDED.has(error.name) ? error.message.slice(0, 300) : "(text withheld)",
          stacktrace: { frames: parseFrames(error.stack) },
        },
      ],
    },
  };
}

/** Turns https://KEY@HOST/PROJECT into the address reports are posted to. */
export function endpoint(dsn: string | undefined): string | null {
  const m = /^https:\/\/([0-9a-f]+)@([\w.-]+)\/(\d+)$/.exec(dsn?.trim() ?? "");
  return m ? `https://${m[2]}/api/${m[3]}/envelope/?sentry_version=7&sentry_client=aletheore-site%2F1&sentry_key=${m[1]}` : null;
}

export async function sendCrash(error: unknown, ctx: CrashContext, dsn: string | undefined, send: typeof fetch = fetch): Promise<boolean> {
  try {
    const url = endpoint(dsn);
    if (!url || !(error instanceof Error)) return false;
    const event = buildEvent(error, ctx);
    const body = [{ event_id: event.event_id, sent_at: new Date().toISOString() }, { type: "event" }, event]
      .map((part) => JSON.stringify(part))
      .join("\n");
    // text/plain keeps this a simple request; no referrer or cookies go with it.
    await send(url, {
      method: "POST",
      body,
      headers: { "Content-Type": "text/plain;charset=UTF-8" },
      credentials: "omit",
      referrerPolicy: "no-referrer",
      keepalive: true,
    });
    return true;
  } catch {
    return false; // reporting must never cause a second error
  }
}

/** Reports errors from the site's own scripts. Browser extensions and injected scripts raise errors on every page too. */
export function watchBrowserErrors(target: Window, report: (error: Error) => void): void {
  const seen = new Set<string>();
  const handle = (error: unknown) => {
    if (!(error instanceof Error) || seen.size >= MAX_PER_PAGE_VIEW) return;
    const frames = parseFrames(error.stack);
    if (!frames.some((f) => f.filename.startsWith("/_next/"))) return;
    const last = frames[frames.length - 1];
    const key = `${error.name}:${last.filename}:${last.lineno}:${last.colno}`;
    if (seen.has(key)) return;
    seen.add(key);
    report(error);
  };
  target.addEventListener("error", (event) => handle(event.error));
  target.addEventListener("unhandledrejection", (event) => handle(event.reason));
}
