// ruleid-next-line: header-log-injection-typescript-hint
res.setHeader("X-Name", req.query.name);
// ok: header-log-injection-typescript-hint
res.setHeader("X-Name", "safe");
// ruleid-next-line: header-log-injection-typescript-hint
logger.error(req.query.name);
// ok: header-log-injection-typescript-hint
logger.warn("safe");
