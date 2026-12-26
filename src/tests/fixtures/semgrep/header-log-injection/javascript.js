// ruleid-next-line: header-log-injection-javascript-hint
res.setHeader("X-Name", req.query.name);
// ok: header-log-injection-javascript-hint
res.setHeader("X-Name", "safe");
// ruleid-next-line: header-log-injection-javascript-hint
logger.error(req.query.name);
// ok: header-log-injection-javascript-hint
logger.warn("safe");
