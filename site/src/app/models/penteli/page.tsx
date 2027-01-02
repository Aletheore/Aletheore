import type { Metadata } from "next";
import Link from "next/link";
import { ExpertMap } from "@/components/labs/expert-map";
import { MarbleStory } from "@/components/labs/marble-story";
import { End } from "@/components/labs/sections";
import { PenteliMark } from "@/components/labs/penteli-mark";
import { CopyPre } from "@/components/site/kit";
import { penteli } from "@/content/labs";
import { PENTELI_RELEASED } from "@/data/launch";

const title = "Penteli: A Coding Model in 10.6 GB";
const description = "Penteli is a 10.56 GB coding model from Aletheore Labs. It fixes bugs and edits code with tools on one 12 GB graphics card.";

export const metadata: Metadata = {
  title,
  description,
  alternates: { canonical: "/models/penteli" },
  openGraph: { type: "website", siteName: "Aletheore", title, description, url: "/models/penteli", images: ["/labs/dawn.jpg"] },
  twitter: { card: "summary_large_image", images: ["/labs/dawn.jpg"] },
};

const [marble, quarry, cut] = penteli.story;
const largest = Math.max(...penteli.sizes.rows.map((r) => r.gb));

export default function PenteliPage() {
  return (
    <div className="lab">
      <MarbleStory>
        {[
          <div key="marble"><h1>{marble.title}</h1><p className="lab-sub">{marble.body}</p></div>,
          <div key="quarry"><h2>{quarry.title}</h2><p className="lab-sub">{quarry.body}</p></div>,
          <div key="cut"><h2>{cut.title}</h2><p className="lab-sub">{cut.body}</p><div className="btns"><Link className="pill lab-pill" href="#run">Run it</Link></div></div>,
        ]}
      </MarbleStory>

      <section className="lab-band lab-band--sea">
        <div className="lab-in">
          <p className="lab-name" data-reveal><PenteliMark />Penteli</p>
          <h2>{penteli.map.title}</h2>
          <figure className="lab-figure"><ExpertMap label={penteli.map.label} /><figcaption>{penteli.map.body}</figcaption></figure>
        </div>
      </section>

      <section className="lab-band lab-band--foam">
        <div className="lab-in">
          <h2>{penteli.facts.title}</h2>
          <dl className="lab-facts">{penteli.facts.items.map((f) => <div key={f.value}><dt>{f.value}</dt><dd>{f.body}</dd></div>)}</dl>
        </div>
      </section>

      <section className="lab-band lab-band--sea">
        <div className="lab-in lab-split">
          <div><h2>{penteli.sizes.title}</h2><p className="lab-sub">{penteli.sizes.body}</p></div>
          <div>
            <ul className="lab-sizes">
              {penteli.sizes.rows.map((r) => (
                <li key={r.name} className={r.ours ? "ours" : undefined}>
                  <h3>{r.name}</h3>
                  <i style={{ width: `${((r.gb / largest) * 100).toFixed(1)}%` }} />
                  <p><b>{r.gb.toFixed(2)} GB</b><span>{r.score}</span></p>
                </li>
              ))}
            </ul>
            <p className="lab-note">{penteli.sizes.note}</p>
          </div>
        </div>
      </section>

      <section className="lab-band lab-band--shelf" id="run">
        <div className="lab-in lab-split">
          <div><h2>{penteli.run.title}</h2><p className="lab-sub">{penteli.run.body}</p></div>
          <div>
            {PENTELI_RELEASED ? <CopyPre code={penteli.run.command} /> : null}
            <dl className="lab-spec">{penteli.run.spec.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          </div>
        </div>
      </section>
      <End />
    </div>
  );
}
