// A fixed-origin client wrapper must not look like a server-side log sink or SSRF.
type ApiAgent = { Articles: { get(slug: string): Promise<unknown> } };

function loadArticle(req: { params: { slug: string } }, agent: ApiAgent) {
  // ok: header-log-injection-typescript-hint
  // ok: ssrf-typescript-hint
  return agent.Articles.get(req.params.slug);
}
