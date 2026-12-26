import type { Metadata } from "next";
import Link from "next/link";
import { Cta } from "@/components/site/cta";
import { DevFlow, type FlowStep } from "@/components/site/dev-flow";
import { Chip, CopyPre, PageHero, Section, Shead, Small } from "@/components/site/kit";
import { ToolExplorer } from "@/components/site/tool-explorer";
import {
  contract, depth, developersHead, flow, flowPanels, languageSupport, mcpHead, mcpSetup, mcpToolNote, mcpTools, queryGroups, queryHead, queryKindCount, quickstart, terminalNote, terminals, toolGroups, toolInfo,
} from "@/data/developers";

export const metadata: Metadata = {
  title: "Local Codebase Analysis: CLI and MCP Server",
  description:
    "Analyze your codebase locally with the Aletheore CLI and MCP server. Map dependencies, search code, and give coding agents file-and-line evidence.",
  alternates: { canonical: "/developers" },
  openGraph: {
    title: "Aletheore Local Codebase Analysis: CLI and MCP Server",
    description: "Install Aletheore from PyPI, scan repositories locally, query AIR evidence, run MCP tools for coding agents, and use AIRview for architecture intelligence.",
    url: "/developers",
  },
};

const scanLines = terminals.find((t) => t.id === "scan")!.lines;
const mcpNames = ["aletheore_overview", "aletheore_neighborhood", "aletheore_get_blast_radius", "aletheore_find_evidence_for_endpoint", "aletheore_ownership", "aletheore_hotspots", "aletheore_search_codebase", "aletheore_symbol_source", "aletheore_verify_citations"];
const mcpLines = [
  { text: "aletheore mcp .", kind: "cmd" },
  ...mcpNames.map((n) => toolInfo.find((t) => t.name === n)).filter((t): t is (typeof toolInfo)[number] => Boolean(t)).map((t) => ({ text: `${t.name.padEnd(38)}${t.group}` })),
  { text: `... ${mcpTools.defaults.length - 9} more, all read-only` },
];
const panels: Record<string, { label: string; lines: { text: string; kind?: string }[] }> = {
  scan: { label: "aletheore scan .", lines: scanLines },
  app: flowPanels.app,
  mcp: { label: "aletheore mcp .", lines: mcpLines },
};
const steps: FlowStep[] = flow.map((f) => ({ id: f.id, k: f.k, title: f.title, body: f.body, ...panels[f.id] }));

export default function DevelopersPage() {
  return (
    <>
      <PageHero eyebrow={developersHead.eyebrow} title={<>Analyze your codebase.<br />Stay <span className="serif">local</span>.</>} intro={developersHead.intro}
        meta={<><Chip tone="stamp">pip install Aletheore</Chip><Chip>{mcpTools.defaults.length} MCP tools</Chip><Chip>{queryKindCount} query kinds</Chip><Chip>AGPL-3.0</Chip></>} />
      <Section id="try-the-demo">
        <Shead eyebrow="No project required" title="Try the local demo" intro="With uv installed, run a scan on a bundled example repository and see the evidence Aletheore returns. No account, API key, or repository setup needed." />
        <CopyPre code="uvx --python 3.12 aletheore demo --plain" />
        <div className="callout" style={{ marginTop: "1.5rem" }}>
          <b>Worked Python example</b>
          <p><Link href="/guides/python-change-impact">Which tests should I run after changing a file?</Link> Trace indirect imports and candidate tests with a disposable sample.</p>
        </div>
      </Section>
      <DevFlow steps={steps} />

      <Section id="quickstart">
        <Shead eyebrow={quickstart.eyebrow} title={quickstart.title} intro={quickstart.intro} />
        <div className="gr g3">
          {quickstart.commands.map((c, i) => (
            <article className="card card--flat" data-reveal style={{ "--i": i } as React.CSSProperties} key={c.title}>
              <h3 style={{ fontSize: "1.2rem", marginTop: 0 }}>{c.title}</h3><CopyPre code={c.code} /><p style={{ fontSize: ".92rem" }}>{c.body}</p>
            </article>
          ))}
        </div>
        <div className="callout" style={{ marginTop: "2rem" }} data-reveal><b>{languageSupport.title}</b><p>{languageSupport.body}</p></div>
        <Small>{terminalNote}</Small>
      </Section>

      <Section id="mcp">
        <Shead eyebrow={mcpHead.eyebrow} title={mcpHead.title} intro={mcpHead.intro} />
        <div className="gr g4" style={{ marginBottom: "2.5rem" }}>
          {mcpHead.features.map((f, i) => (
            <article className="card" data-reveal style={{ "--i": i } as React.CSSProperties} key={f.name}><code style={{ color: "var(--stamp)", fontSize: ".85rem" }}>{f.name}</code><p style={{ fontSize: ".93rem" }}>{f.body}</p></article>
          ))}
        </div>
        <div className="card card--flat" data-reveal style={{ marginBottom: "2.5rem" }}>
          <h3 style={{ marginTop: 0, fontSize: "1.2rem" }}>{mcpSetup.title}</h3><CopyPre code={mcpSetup.code} /><p style={{ fontSize: ".92rem" }}>{mcpSetup.body}</p>
        </div>
        <ToolExplorer tools={toolInfo} groups={toolGroups} />
        <Small>{mcpToolNote}</Small>
      </Section>

      <Section id="query">
        <Shead eyebrow={queryHead.eyebrow} title={queryHead.title} />
        <div className="gr g3">
          {queryGroups.map(([g, kinds], i) => (
            <article className="card card--flat" data-reveal style={{ "--i": i } as React.CSSProperties} key={g}>
              <h3 style={{ fontSize: "1.1rem", marginTop: 0 }}>{g}</h3>
              <div className="readers">{kinds.map((k) => <Chip key={k}>{k}</Chip>)}</div>
            </article>
          ))}
        </div>
      </Section>

      <Section id="contract">
        <Shead eyebrow={contract.eyebrow} title={contract.title} intro={contract.intro} />
        <div className="files">
          {contract.files.map((f, i) => <article className="card" data-reveal style={{ "--i": i } as React.CSSProperties} key={f.name}><code>{f.name}</code><p style={{ fontSize: ".93rem" }}>{f.body}</p></article>)}
        </div>
        <div className="readers" data-reveal><Chip tone="stamp">read by</Chip>{contract.readers.map((r) => <Chip key={r}>{r}</Chip>)}</div>
      </Section>

      <Section id="depth">
        <Shead eyebrow={depth.eyebrow} title={depth.title} />
        <div className="gr g3">
          {depth.cards.map((c, i) => <article className="card" data-reveal style={{ "--i": i } as React.CSSProperties} key={c.title}><span className="card__n">{c.tag}</span><h3>{c.title}</h3><p>{c.body}</p></article>)}
        </div>
      </Section>
      <Cta />
    </>
  );
}
