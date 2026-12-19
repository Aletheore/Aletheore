// ruleid-next-line: ssrf-javascript-hint
fetch(req.query.url);
// ok: ssrf-javascript-hint
fetch("https://api.example.test/status");

async function koaProxy(ctx) {
  // ruleid-next-line: ssrf-javascript-hint
  await fetch(ctx.query.url);
  // ok: ssrf-javascript-hint
  await fetch("https://api.example.test/status");
}
