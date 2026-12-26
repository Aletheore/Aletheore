"use client";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { changelogEntries, type ChangelogTag } from "@/data/changelog";
import { clamp, onFrame } from "@/lib/motion";

const TAGS: ("all" | ChangelogTag)[] = ["all", "security", "feature", "fix", "perf"];
// timeZone UTC matches the UTC midnight parsed here; without it the shown day depended on the runtime's timezone.
const fmtDay = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "numeric" });
const fmtMonth = (ym: string) => new Date(`${ym}-01T00:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", month: "long", year: "numeric" });

export function ChangelogList() {
  // /changelog#security opens on the security filter until the visitor picks another.
  const hash = useSyncExternalStore((cb) => { addEventListener("hashchange", cb); return () => removeEventListener("hashchange", cb); }, () => location.hash, () => "");
  const [picked, setTag] = useState<"all" | ChangelogTag | null>(null);
  const tag = picked ?? (hash === "#security" ? "security" : "all");
  const [q, setQ] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const fill = useRef<HTMLDivElement>(null);

  const months = useMemo(() => {
    const t = q.trim().toLowerCase();
    const es = [...changelogEntries].sort((a, b) => b.date.localeCompare(a.date))
      .filter((e) => (tag === "all" || e.tags.includes(tag)) && (!t || `${e.title} ${e.body}`.toLowerCase().includes(t)));
    const m = new Map<string, typeof es>();
    es.forEach((e) => { const k = e.date.slice(0, 7); m.set(k, [...(m.get(k) ?? []), e]); });
    return { groups: [...m], count: es.length };
  }, [tag, q]);

  useEffect(() => onFrame(() => {
    const r = list.current?.getBoundingClientRect();
    if (r && fill.current) fill.current.style.transform = `scaleY(${clamp((innerHeight * 0.55 - r.top) / Math.max(1, r.height))})`;
  }), []);

  return (
    <section className="section section--flush" style={{ maxWidth: "62rem" }}>
      <div className="cl-bar">
        {TAGS.map((t) => <button type="button" className="chip" key={t} aria-pressed={tag === t} onClick={() => setTag(t)}>{t}</button>)}
        <input className="search" type="search" placeholder="Search changes" aria-label="Search the changelog" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="tool-count" aria-live="polite">{months.count} {months.count === 1 ? "entry" : "entries"}</span>
      </div>
      <div className="tl" ref={list}>
        <div className="tl-spine"><div className="tl-fill" ref={fill} /></div>
        {months.groups.map(([ym, es]) => (
          <div className="month" key={ym}>
            <h3>{fmtMonth(ym)}</h3>
            {es.map((e) => (
              <article className="entry" data-tags={e.tags.join(" ")} key={e.date + e.title}>
                <div className="entry__top">
                  <time dateTime={e.date}>{fmtDay(e.date)}</time>
                  {e.tags.map((t) => <span className={`chip${t === "security" ? " chip--stamp" : ""}`} key={t}>{t}</span>)}
                </div>
                <h4>{e.title}</h4>
                <p>{e.body}</p>
                {e.responseTime ? <div className="fixed">Fixed in {e.responseTime}</div> : null}
                {e.link ? (e.link.href.startsWith("/") ? <Link className="lk" href={e.link.href}>{e.link.label} →</Link> : <a className="lk" href={e.link.href} rel="noopener">{e.link.label} →</a>) : null}
              </article>
            ))}
          </div>
        ))}
      </div>
    </section>
  );
}
