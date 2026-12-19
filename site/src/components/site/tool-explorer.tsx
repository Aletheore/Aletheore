"use client";
import { useMemo, useState } from "react";

export type Tool = { name: string; group: string; description: string; optional?: boolean };

export function ToolExplorer({ tools, groups }: { tools: readonly Tool[]; groups: readonly string[] }) {
  const [q, setQ] = useState("");
  const [group, setGroup] = useState("All");
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    return tools.filter((x) => (group === "All" || x.group === group) && (!t || `${x.name} ${x.description} ${x.group}`.toLowerCase().includes(t)));
  }, [q, group, tools]);
  return (
    <div id="tools">
      <div className="toolbar">
        <input className="search" type="search" placeholder={`Search ${tools.length} tools`} aria-label="Search MCP tools" value={q} onChange={(e) => setQ(e.target.value)} />
        {["All", ...groups].map((g) => <button type="button" className="chip" key={g} aria-pressed={group === g} onClick={() => setGroup(g)}>{g}</button>)}
      </div>
      <p className="tool-count" aria-live="polite">{shown.length} of {tools.length} tools</p>
      <div className="tools" style={{ marginTop: "1rem" }}>
        {shown.map((t) => (
          <article className="tool" key={t.name}>
            <code>{t.name}</code><span className="chip">{t.group}{t.optional ? " · optional" : ""}</span><p>{t.description}</p>
          </article>
        ))}
      </div>
    </div>
  );
}
