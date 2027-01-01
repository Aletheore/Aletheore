// ruleid-next-line: header-log-injection-typescript-hint
res.setHeader("X-Name", req.query.name);
// ok: header-log-injection-typescript-hint
res.setHeader("X-Name", "safe");
// ruleid-next-line: header-log-injection-typescript-hint
logger.error(req.query.name);
// ok: header-log-injection-typescript-hint
logger.warn("safe");

router.post('/proxy', (r, response) => {
  // ruleid-next-line: header-log-injection-typescript-hint
  response.setHeader("X-Name", r.body.name);
});

const parserState = { body: { name: "parser state" } };
// ok: header-log-injection-typescript-hint
res.setHeader("X-Name", parserState.body.name);
