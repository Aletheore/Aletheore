import type { Metadata } from "next";
import { PrReviewScene } from "@/components/scenes/pr-review-scene";
import { ReviewLoop } from "@/components/scenes/review-loop";
import { Reveal } from "@/components/site/reveal";
import { Testimonial } from "@/components/sections/testimonial";
import { StatRow } from "@/components/site/stat-row";
import { Section } from "@/components/site/section";
import { getStartedHref, installGitHubAppHref } from "@/data/site-links";

export const metadata: Metadata = {
  title: "PR Reviews: AI review on every pull request",
  description: "Aletheore reviews each push to an open pull request and comments on the lines that matter. 20 free reviews a month on every GitHub install; paid plans from $6.",
  alternates: { canonical: "/pr-reviews" },
};

const controls = [
  ["Skips the noise", "Dependabot, Renovate, pre-commit-ci and Snyk PRs, drafts, [skip review] or [no review] titles, and the skip-review label are not reviewed."],
  ["Force a review", "Add the aletheore-review label to review any pull request, including ones that would be skipped."],
  ["Dismiss by replying", "Reply /dismiss to a finding to drop it. Findings in files under ignored_paths are never raised."],
  ["One-click fixes", "A confident fix renders as a GitHub suggested change. A second model checks it first; less certain fixes stay as plain text."],
] as const;

const tiers = [
  ["Free", "20 reviews a month", "On every GitHub install, no card needed. A pull request counts once a month however often you push."],
  ["Flash Lite", "$6/mo · $3 of credit", "Reviews every push with broad coverage at a low cost per review. Built for small teams."],
  ["Flash", "$15/mo · $8 of credit", "Reviews every push with a tighter bar: fewer findings, each one worth your time."],
] as const;

const btn = "inline-flex min-h-11 items-center px-5 py-3 font-display text-[13.5px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink";

export default function PrReviewsPage() {
  return (
    <>
      <header className="mx-auto grid max-w-[1080px] items-center gap-10 px-8 pb-12 pt-16 md:grid-cols-[1.05fr_0.95fr] md:pt-24">
        <div>
        <p className="eyebrow eyebrow--section mb-3">PR Reviews</p>
        <h1 className="max-w-[18ch] text-balance font-display text-[clamp(32px,5.2vw,58px)] font-bold leading-[1.05] tracking-[-0.02em]">A reviewer that shows its evidence.</h1>
        <p className="mt-5 max-w-[60ch] text-[15.5px] leading-[1.7] text-muted">Aletheore reads the whole change on every push, comments on the lines that matter, and drops the findings that do not hold up. Free for up to 20 pull requests a month on every GitHub install.</p>
        <div className="mt-7 flex flex-wrap gap-3">
          <a href={installGitHubAppHref} className={`${btn} bg-accent font-semibold text-on-accent`}>Install the GitHub App</a>
          <a href="/pricing" className={`${btn} border border-line-strong hover:border-accent`}>See pricing</a>
        </div>
      </div>
        <ReviewLoop />
      </header>

      <Section id="proof" eyebrow="Measured on real pull requests" title="Catches about 6 in 10 known bugs, and most of what it says holds up."
        intro={<>Our latest internal run (2 December 2026) of the Flash review as it ships today, on 50 real pull requests with 173 known bugs. Beyond the known bugs it also raises extra findings; we checked each one against the diff and the surrounding code. This is a single run with a single reviewer, so treat it as an internal estimate. It is not yet in our public benchmarks repo; <a className="underline decoration-stamp underline-offset-4" href="/benchmarks">older, reproducible runs are on the benchmarks page</a>.</>}>
        <Reveal>
          <StatRow stats={[
            { value: "59.5%", label: "Known bugs caught", sub: "103 of 173, across 50 real pull requests" },
            { value: "89%", label: "Findings that were accurate", sub: "212 of 237 were true, specific claims, checked against the code; 123 (52%) were real defects" },
            { value: "1.7¢", label: "Average model cost per review", sub: "Flash, measured on the same 50 pull requests" },
          ]} />
        </Reveal>
      </Section>

      <PrReviewScene />

      <Section id="example" eyebrow="A real finding" title="What a comment looks like on real code."
        intro={<>From our benchmark run on a public pull request, <a className="underline decoration-stamp underline-offset-4" href="https://github.com/grafana/grafana/pull/90045">grafana/grafana#90045</a>. Human reviewers had flagged the same problem. The comment text is the review&apos;s own output from that run, unedited.</>}>
        <Reveal>
          <div className="max-w-[780px] overflow-hidden rounded-[6px] border border-line-strong bg-term shadow-[0_18px_40px_-24px_rgba(0,0,0,0.7)]">
            <div className="border-b border-line px-4 py-2.5 font-display text-[11.5px] text-muted">pkg/apiserver/rest/dualwriter_mode3.go · DeleteCollection</div>
            <pre className="overflow-x-auto py-3 font-display text-[12.5px] leading-[1.9]"><code className="block">
                <span className="flex w-max min-w-full gap-3 px-4"><span className="w-3 shrink-0 text-faint"> </span><span>{"go func() {"}</span></span>
                <span className="flex w-max min-w-full gap-3 px-4"><span className="w-3 shrink-0 text-faint"> </span><span>{"    startLegacy := time.Now()"}</span></span>
                <span className="flex w-max min-w-full gap-3 px-4"><span className="w-3 shrink-0 text-faint"> </span><span>{"    _, err := d.Legacy.DeleteCollection(ctx, deleteValidation, options, listOptions)"}</span></span>
                <span className="flex w-max min-w-full gap-3 px-4 bg-success/10"><span className="w-3 shrink-0 text-success">+</span><span>{"    d.recordStorageDuration(err != nil, mode3Str, options.Kind, method, startLegacy)"}</span></span>
                <span className="flex w-max min-w-full gap-3 px-4"><span className="w-3 shrink-0 text-faint"> </span><span>{"}()"}</span></span>
            </code></pre>
            <div className="mx-4 mb-4 rounded-[4px] border border-line-strong bg-raised p-4 text-[13px] leading-[1.6]">
              <p className="mb-1 font-display text-[11px] text-faint">aletheore · DeleteCollection</p>
              <p className="font-semibold">recordStorageDuration called instead of recordLegacyDuration in DeleteCollection</p>
              <p className="mt-1 text-muted">Inside the async Legacy.DeleteCollection goroutine, <code className="font-display text-[12px]">d.recordStorageDuration</code> is called with <code className="font-display text-[12px]">startLegacy</code> instead of <code className="font-display text-[12px]">d.recordLegacyDuration</code>, attributing Legacy durations and errors to Storage metrics.</p>
            </div>
          </div>
        </Reveal>
      </Section>

      <Section id="control" eyebrow="You stay in control" title="Quiet by default, and yours to steer.">
        <div className="grid gap-px border border-line bg-line sm:grid-cols-2">
          {controls.map(([t, b], i) => (
            <Reveal key={t} delay={i * 90} className="bg-paper p-6">
              <p className="mb-2 font-display text-[14px] font-semibold">{t}</p>
              <p className="text-[14.5px] leading-[1.65] text-muted">{b}</p>
            </Reveal>
          ))}
        </div>
      </Section>

      <Testimonial />

      <Section id="plans" eyebrow="Plans" title="Pick how thorough it should be."
        intro={<>Start free, with no card. Flash Lite&apos;s $3 of monthly credit covers about 750 reviews, which is under a cent each. Credit and top-ups are on the <a className="underline decoration-stamp underline-offset-4" href="/pricing">pricing page</a>.</>}>
        <div className="grid gap-px border border-line bg-line sm:grid-cols-3">
          {tiers.map(([n, a, d], i) => (
            <Reveal key={n} delay={i * 110} className="bg-paper p-6">
              <p className="font-display text-[15px] font-semibold">{n}</p>
              <p className="mb-3 mt-1 font-display text-[12px] text-stamp">{a}</p>
              <p className="text-[14px] leading-[1.65] text-muted">{d}</p>
            </Reveal>
          ))}
        </div>
      </Section>

      <section className="mx-auto max-w-[1080px] px-8 py-16">
        <Reveal className="border border-line bg-raised p-8 md:p-10">
          <h2 className="font-display text-[clamp(24px,3.2vw,34px)] font-bold leading-[1.1] tracking-[-0.015em]">Try it on your next pull request.</h2>
          <p className="mt-4 max-w-[54ch] text-[14.5px] leading-[1.7] text-muted">Install the app, open a pull request, read the comments. Prefer to start local? The CLI audit is free and open source.</p>
          <div className="mt-6 flex flex-wrap gap-3">
            <a href={installGitHubAppHref} className={`${btn} bg-accent font-semibold text-on-accent`}>Install the GitHub App</a>
            <a href={getStartedHref} className={`${btn} border border-line-strong hover:border-accent`}>Start a free audit</a>
          </div>
        </Reveal>
      </section>
    </>
  );
}
