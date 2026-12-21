import { home } from "@/content/home";
import { installGitHubAppHref } from "@/data/site-links";
import Link from "next/link";

/** The closing band: pitch, a terminal, and the wordmark sized edge to edge by <Motion/>. */
export function Cta() {
  const c = home.cta;
  return (
    <section className="cta" id="install" aria-labelledby="cta-title">
      <div className="cta__grid">
        <div data-reveal>
          <span className="eyebrow">Open source · AGPL-3.0 · local-first</span>
          <h2 id="cta-title">{c.title}</h2>
          <p>{c.body}</p>
          <div className="btns">
            <a className="pill pill--solid" href={installGitHubAppHref} rel="noopener">Install the GitHub App <span className="arr">→</span></a>
            <Link className="pill pill--ghost" href="/pricing">See pricing</Link>
          </div>
        </div>
        <div className="term" data-reveal style={{ "--i": 2 } as React.CSSProperties} role="img" aria-label="Terminal: aletheore scan output">
          <div className="term__bar"><i /><i /><i /><span>~/your-repo</span></div>
          {c.terminal.map((l, i) => (
            <div key={i} className={`l${i === 0 ? " cmd" : l.startsWith("Evidence") || l.startsWith("Snapshot") ? " ok" : ""}`}>{i === 0 ? l.replace(/^\$ /, "") : l}</div>
          ))}
        </div>
      </div>
      <div className="wm-wrap" aria-hidden="true"><span className="wordmark">aletheore</span></div>
    </section>
  );
}
