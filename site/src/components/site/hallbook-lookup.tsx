"use client";
import { useState } from "react";

type Skill = { title: string; description: string; shelf: string; license: string; quality: number };
type Example = { confidence: string; note?: string; top?: Skill | null; alternatives?: { title: string }[] };

export function HallbookLookup({ queries, examples }: { queries: readonly string[]; examples: Record<string, Example> }) {
  const [q, setQ] = useState(queries[0] ?? "");
  const x = examples[q] ?? { confidence: "low", top: null };
  return (
    <div className="lookup" id="lookup">
      <div className="lookup__in">
        {queries.map((k) => <button type="button" className="chip" key={k} aria-pressed={k === q} onClick={() => setQ(k)}>“{k}”</button>)}
        <p className="small">Real lookups against the catalogue, run locally. No download, no sign-in, no network call.</p>
      </div>
      <div className="lookup__out" aria-live="polite">
        <div className="lk-head">
          <span className={`chip ${x.confidence === "high" ? "chip--ok" : "chip--stamp"}`}><i className="d" />{x.confidence} confidence</span>
          <span className="mono lk-call">aletheore_find_skill(&quot;{q}&quot;)</span>
        </div>
        {x.top ? (
          <>
            <h3>{x.top.title}</h3>
            <p className="lk-desc">{x.top.description}</p>
            <div className="lk-meta"><span className="chip">{x.top.shelf}</span><span className="chip">{x.top.license}</span><span className="chip">quality {x.top.quality}/5</span></div>
          </>
        ) : (
          <><h3>Nothing fits.</h3><p className="lk-desc">When it is not sure, it says so. Your agent carries on without a wrong guide in its head.</p></>
        )}
        <p className="lk-note">{x.note}</p>
        {x.alternatives?.length ? <div className="lk-alts"><b>Also near</b>{x.alternatives.map((a) => <span key={a.title}>{a.title}</span>)}</div> : null}
      </div>
    </div>
  );
}
