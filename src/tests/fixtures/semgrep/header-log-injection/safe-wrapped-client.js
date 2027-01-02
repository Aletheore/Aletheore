// A fixed-origin client wrapper must not look like a server-side log sink or SSRF.
function loadArticle(req, agent) {
  // ok: header-log-injection-javascript-hint
  // ok: ssrf-javascript-hint
  return agent.Articles.get(req.params.slug);
}
