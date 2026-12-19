/** Renders a policy page with a contents list built from its headings. The HTML is our own committed copy, not user input. */
const slug = (s: string) => s.toLowerCase().replace(/<[^>]+>/g, "").replace(/&[a-z]+;/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

export function LegalPage({ title, updated, html }: { title: string; updated: string; html: string }) {
  const toc: [string, string][] = [];
  const body = html.replace(/<h2>([\s\S]*?)<\/h2>/g, (_, t: string) => {
    let id = slug(t) || "section";
    if (toc.some(([x]) => x === id)) id = `${id}-${toc.length}`;
    toc.push([id, t.replace(/<[^>]+>/g, "")]);
    return `<h2 id="${id}">${t}</h2>`;
  });
  return (
    <>
      <header className="phero"><span className="eyebrow">Legal</span><h1>{title}</h1><p>{updated}</p></header>
      <div className="with-toc">
        <nav className="toc" aria-label="On this page"><h6>{title}</h6>{toc.map(([id, t]) => <a key={id} href={`#${id}`}>{t}</a>)}</nav>
        <article className="prose" dangerouslySetInnerHTML={{ __html: body }} />
      </div>
    </>
  );
}
