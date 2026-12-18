// ruleid-next-line: ssrf-javascript-hint
fetch(req.query.url);
// ok: ssrf-javascript-hint
fetch("https://api.example.test/status");
