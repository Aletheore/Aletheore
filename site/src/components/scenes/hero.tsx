import { Button } from "@/components/ui/button";
import { getStartedHref, installGitHubAppHref } from "@/data/site-links";
import { EvidenceHub } from "./evidence-hub";

export function Hero() {
  return (
    <section className="mx-auto grid max-w-[1080px] items-center gap-8 px-8 pb-10 pt-14 md:grid-cols-[1.05fr_0.95fr] md:pt-16">
      <div>
        <p className="eyebrow mb-3"><span className="live-dot" aria-hidden="true" />Evidence-driven code intelligence</p>
        <h1 className="text-balance font-display text-[clamp(30px,4.4vw,46px)] font-bold leading-[1.06] tracking-[-0.02em]">
          AI code intelligence that has to <span className="text-stamp">show its work.</span>
        </h1>
        <p className="mt-5 max-w-[52ch] text-[16px] leading-[1.65] text-muted">
          Aletheore reviews, audits, and monitors repositories with every finding traced back to source evidence: file,
          line, symbol, owner, commit, dependency, and risk.
        </p>
        <div className="mt-7 flex flex-wrap items-center gap-3">
          <Button asChild size="lg"><a href={getStartedHref}>Start Free Audit</a></Button>
          <Button asChild size="lg" variant="secondary"><a href={installGitHubAppHref} rel="noopener">Install the GitHub App</a></Button>
          <Button asChild size="lg" variant="ghost"><a href="https://github.com/Aletheore/Aletheore" rel="noopener">View on GitHub</a></Button>
        </div>
        <p className="mt-4 text-[13.5px] text-muted">
          Free on every GitHub install: AI reviews on up to 20 pull requests a month. Paid plans from $6.
        </p>
        <a href="#walkthrough" className="mt-3 inline-block font-display text-[12px] text-ink underline underline-offset-4">
          Watch the developer walkthrough →
        </a>
        <p className="mt-5 flex flex-wrap gap-x-5 font-display text-[11.5px] text-faint">
          <span>Open-source CLI</span><span>Local-first</span><span>Hosted GitHub App</span>
        </p>
      </div>
      <div className="relative">
        <EvidenceHub />
      </div>
    </section>
  );
}
