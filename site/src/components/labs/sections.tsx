// Server-rendered parts shared by the Labs pages. Styles are in app/labs.css.
import Link from "next/link";
import { labs } from "@/content/labs";
import { getStartedHref } from "@/data/site-links";
import { MountainScene } from "./mountain-scene";

export const Work = () => (
  <div className="lab-work">
    {labs.work.map((w) => <div key={w.title}><b>{w.value}</b><h3>{w.title}</h3><p>{w.body}</p></div>)}
  </div>
);

export function Repos({ heading: H = "h2" }: { heading?: "h1" | "h2" }) {
  return (
    <section className={`lab-band lab-band--sea${H === "h1" ? " lab-band--first" : ""}`}>
      <div className="lab-in lab-split">
        <div><H>{labs.openSource.title}</H><p className="lab-sub">{labs.openSource.body}</p></div>
        <ul className="lab-repos">
          {labs.repos.map((r) => (
            <li key={r.name}>
              {r.href ? <a href={r.href} rel="noopener">{r.name}</a> : <span>{r.name}</span>}
              <p>{r.body}</p>
              <span>{r.href ? "Public" : "With the release"}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export const End = () => (
  <section className="lab-paint lab-end">
    <MountainScene view="dawn" />
    <div className="lab-in"><h2>{labs.end.title}</h2><div className="btns"><Link className="pill lab-pill" href={getStartedHref}>{labs.end.cta}</Link></div></div>
  </section>
);
