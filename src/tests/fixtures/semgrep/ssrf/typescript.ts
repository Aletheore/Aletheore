// ruleid-next-line: ssrf-typescript-hint
fetch(req.query.url);
// ok: ssrf-typescript-hint
fetch("https://api.example.test/status");
const parsedTarget = new URL(req.query.url);
// ruleid-next-line: ssrf-typescript-hint
fetch(parsedTarget);

async function koaProxy(ctx: KoaContext) {
  // ruleid-next-line: ssrf-typescript-hint
  await fetch(ctx.params.url);
  // ok: ssrf-typescript-hint
  await fetch("https://api.example.test/status");
}
// ruleid-next-line: ssrf-typescript-hint
undici.request(req.query.url);
// ruleid-next-line: ssrf-typescript-hint
undici.fetch(req.query.url);
// ok: ssrf-typescript-hint
undici.request("https://api.example.test/status");
