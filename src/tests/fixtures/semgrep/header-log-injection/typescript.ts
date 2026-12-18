// ruleid-next-line: header-log-injection-typescript-hint
res.setHeader("X-Name", req.query.name);
// ok: header-log-injection-typescript-hint
res.setHeader("X-Name", "safe");
