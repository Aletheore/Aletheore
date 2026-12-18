// ruleid-next-line: header-log-injection-javascript-hint
res.setHeader("X-Name", req.query.name);
// ok: header-log-injection-javascript-hint
res.setHeader("X-Name", "safe");
