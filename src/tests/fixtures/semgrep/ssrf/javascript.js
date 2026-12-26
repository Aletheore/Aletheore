// ruleid-next-line: ssrf-javascript-hint
fetch(req.query.url);
// ok: ssrf-javascript-hint
fetch("https://api.example.test/status");
const parsedTarget = new URL(req.query.url);
// ruleid-next-line: ssrf-javascript-hint
fetch(parsedTarget);

async function koaProxy(ctx) {
  // ruleid-next-line: ssrf-javascript-hint
  await fetch(ctx.query.url);
  // ok: ssrf-javascript-hint
  await fetch("https://api.example.test/status");
}
// ruleid-next-line: ssrf-javascript-hint
undici.request(req.query.url);
// ruleid-next-line: ssrf-javascript-hint
undici.fetch(req.query.url);
// ok: ssrf-javascript-hint
undici.request("https://api.example.test/status");
