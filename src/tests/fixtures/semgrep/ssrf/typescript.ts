// ruleid-next-line: ssrf-typescript-hint
fetch(req.query.url);
// ok: ssrf-typescript-hint
fetch("https://api.example.test/status");
