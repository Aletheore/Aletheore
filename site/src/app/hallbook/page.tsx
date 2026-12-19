import type { Metadata } from "next";
import { Cta } from "@/components/site/cta";
import { HallbookLookup } from "@/components/site/hallbook-lookup";
import { Bars, Chip, CopyPre, PageHero, Section, Shead, Small, Stats } from "@/components/site/kit";
import { HALLBOOK_LAUNCHED } from "@/data/launch";
import { exampleQueries, hallbook, receipts as r } from "@/data/hallbook";
import { hallbookCopy } from "@/data/hallbook-copy";

export const metadata: Metadata = {
  title: "Hallbook: curated agent skills, read locally",
  description: hallbookCopy.summary,
  alternates: { canonical: "/hallbook" },
  // Indexed: Hallbook has been launched since Aletheore 0.10.0. Switching it off (NEXT_PUBLIC_HALLBOOK_LAUNCHED=0, see
  // data/launch.ts) is the way back, and only then does this page become noindex.
  ...(HALLBOOK_LAUNCHED ? {} : { robots: { index: false, follow: false } }),
};

const st = hallbook.stats;
const custom = [
  ["Add one from a file", hallbookCopy.addCommand, "Custom skills are found by name, and the original is kept as a .bak if you add it again."],
  ["Let your agent save it", "Save what we just figured out as a skill called deploy-checklist.", "The agent calls aletheore_add_custom_skill. Next session, any agent can find it."],
  ["Take it with you", "aletheore login", "Sign in once and your custom skills follow your account to your other machines."],
] as const;
const dim = (i: number) => ({ "--i": i }) as React.CSSProperties;

export default function HallbookPage() {
  return (
    <>
      <PageHero wide eyebrow="Hallbook" title={<>The right <span className="serif">skill</span>, in one call.</>} intro={hallbookCopy.summary}
        meta={<><Chip tone="stamp">{st.total.toLocaleString("en-US")} curated skills</Chip><Chip>{st.categories} categories</Chip><Chip>{st.licenses.map((l) => l[0]).join(" · ")} only</Chip></>} />

      {HALLBOOK_LAUNCHED ? null : (
        <section className="section section--flush"><p className="small" style={{ fontSize: "1rem" }}>Hallbook arrives with the next Aletheore release. The install and setup commands appear here when it is out; until then they would not work.</p></section>
      )}

      <Section id="lookup">
        <Shead eyebrow="1" title="One call, then your agent moves on" intro="Agents lose time searching for the right skill, then searching again. Hallbook answers in a single call, and when it is not sure it says so. Pick a vague request:" />
        <HallbookLookup queries={exampleQueries} examples={hallbook.examples as never} />
      </Section>

      <Section id="no-setup">
        <Shead eyebrow="2" title="Nothing to install per skill, per agent" intro={hallbookCopy.noSetup} />
        <div className="steps3">
          <article className="card card--flat" data-reveal><span className="card__n">01</span><h3>Connect once</h3>{HALLBOOK_LAUNCHED ? <CopyPre code="aletheore mcp-install . --target cursor" /> : null}<p style={{ fontSize: ".92rem" }}>As you would any MCP server. Nothing to copy, no plugin to install, no restart.</p></article>
          <article className="card card--flat" data-reveal style={dim(1)}><span className="card__n">02</span><h3>Ask your agent</h3>{HALLBOOK_LAUNCHED ? <CopyPre code="Use the Aletheore skills available to you." /> : null}<p style={{ fontSize: ".92rem" }}>One line in the prompt moves usage from {r.useNothing.display} to {r.useSaid.display}.</p></article>
          <article className="card card--flat" data-reveal style={dim(2)}><span className="card__n">03</span><h3>Folders we never write to</h3>
            <div className="readers">{["~/.claude/skills", "~/.codex/skills", "~/.agents/skills"].map((f) => <span className="chip" style={{ textDecoration: "line-through" }} key={f}>{f}</span>)}</div></article>
        </div>
      </Section>

      <Section id="custom">
        <Shead eyebrow="3" title="Your own skills live here too" intro={hallbookCopy.customBefore + hallbookCopy.customMarked} />
        <div className="steps3">
          {custom.map(([t, c, n], i) => <article className="card card--flat" data-reveal style={dim(i)} key={t}><span className="card__n">0{i + 1}</span><h3>{t}</h3>{HALLBOOK_LAUNCHED ? <CopyPre code={c} /> : <p className="small">Available with the next Aletheore release.</p>}<p style={{ fontSize: ".92rem" }}>{n}</p></article>)}
        </div>
        <Small>Custom skills show up in search and in the one-call lookup next to the {st.total.toLocaleString("en-US")} catalogue ones, with ids like custom/deploy-checklist. They are stored on your machine. Once you sign in, each one you add or change is also sent to your Aletheore account, stored there as plain text, and synced to your other machines, so keep secrets out of them.</Small>
      </Section>

      <Section id="shelves">
        <Shead eyebrow="4" title="Six shelves" intro="Chosen for work that agents actually do. Counts are read from the catalogue." />
        <Bars title="Skills per shelf" max={st.shelves[0].count} rows={st.shelves.map((s) => ({ label: s.name, note: s.top.join(" · "), v: s.count, display: String(s.count) }))} />
      </Section>

      <Section id="vetting">
        <Shead eyebrow="5" title="What we check before a skill ships" intro={hallbookCopy.vettingIntro} />
        <ol className="checks">
          {hallbookCopy.vettingChecks.map(([t, b], i) => <li key={t} data-n={i + 1} data-reveal style={dim(i)}><b>{t}</b><p>{b}</p></li>)}
        </ol>
        <Stats items={[
          { value: String(r.riskyHits.value), label: "hits from a broader curation-time scan", sub: "all turned out to be documentation or benign examples" },
          { value: String(r.heldBack.value), label: "candidates held back, then reviewed", sub: "most were false alarms" },
          { value: String(r.writesToAgentFolders.value), label: "skills written into your agent's folders" },
        ]} />
      </Section>

      <Section id="receipts">
        <Shead eyebrow="6" title="Receipts" intro="We measured it, including the parts that did not go our way. Our own tests on this catalogue, October 2026." />
        <Bars title={`Finding the right skill from a vague request (${r.heldoutQueries.value} held-out requests)`} max={100} rows={[
          { label: "First result is the right skill", v: r.findFirst.value, display: r.findFirst.display, ours: true, note: `before: ${r.findFirst.before?.display}` },
          { label: "Right skill in the top five", v: r.findTopFive.value, display: r.findTopFive.display, ours: true, note: `before: ${r.findTopFive.before?.display}` },
        ]} />
        <Bars title={'When it says "high", it is right'} max={100} rows={[{ label: "Confident answer is right", v: r.confidentPrecision.value, display: r.confidentPrecision.display, ours: true }]} />
        <Bars title="Getting your agent to use it (share of runs that called Hallbook)" max={100} rows={[
          { label: "You say it in the prompt", v: r.useSaid.value, display: r.useSaid.display, ours: true },
          { label: "One line in AGENTS.md", v: r.useAgentsMd.value, display: r.useAgentsMd.display },
          { label: "Nothing said", v: r.useNothing.value, display: r.useNothing.display },
        ]} />
        <div className="tbl" data-reveal role="region" aria-label="The same question on other agents" tabIndex={0} style={{ marginTop: "2rem" }}>
          <table>
            <caption>The same question on other agents, counted in runs that called Hallbook. Small samples, so read the direction, not the decimals. &ldquo;Snippet&rdquo; is the one line in the agent&apos;s own instructions file.</caption>
            <thead><tr><th>Agent</th><th className="num">Nothing said</th><th className="num">Snippet</th><th className="num">Say it</th></tr></thead>
            <tbody>{r.agentUse.rows.map((a) => <tr key={a.agent}><td>{a.agent}</td><td className="num">{a.nothing[0]} of {a.nothing[1]}</td><td className="num">{a.snippet[0]} of {a.snippet[1]}</td><td className="num">{a.say[0]} of {a.say[1]}</td></tr>)}</tbody>
          </table>
        </div>
        <div className="callout" style={{ marginTop: "2rem" }} data-reveal><b>{hallbookCopy.benchmark.question}</b><p>{hallbookCopy.benchmark.body} {hallbookCopy.benchmark.marked}</p></div>
        <Small>{hallbookCopy.access.before + hallbookCopy.access.marked + hallbookCopy.access.after}</Small>
      </Section>
      {HALLBOOK_LAUNCHED ? (
        <Section id="install">
          <Shead eyebrow="Use it" title="Install it. Then just ask your agent to use the skills." />
          <div className="steps3">
            <article className="card card--flat" data-reveal><span className="card__n">1</span><h3>Install and start the server</h3><CopyPre code={"pip install aletheore\naletheore mcp ."} /></article>
            <article className="card card--flat" data-reveal><span className="card__n">2</span><h3>Say it</h3><CopyPre code="Use the Aletheore skills available to you for this task." /></article>
            <article className="card card--flat" data-reveal><span className="card__n">3</span><h3>Or make it automatic</h3><CopyPre code="aletheore hallbook hook" /><p style={{ fontSize: ".92rem" }}>A Claude Code prompt hook.</p></article>
          </div>
          <Small>Built on MCP, so any MCP agent can call it. We have tried it with OpenCode, Antigravity CLI, Codex CLI and Claude Code subagents. Agents rarely reach for it on their own, so add the one line to your prompt or use the hook.</Small>
        </Section>
      ) : null}
      <Cta />
    </>
  );
}
