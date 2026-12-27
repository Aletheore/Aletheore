import type { Metadata } from "next";
import Link from "next/link";
import { ExpertMap } from "@/components/labs/expert-map";
import { OceanStory } from "@/components/labs/ocean-story";
import { End } from "@/components/labs/sections";
import { TethysMark } from "@/components/labs/tethys-mark";
import { CopyPre } from "@/components/site/kit";
import { tethys } from "@/content/labs";
import { TETHYS_RELEASED } from "@/data/launch";

const title = "Tethys: A Coding Model in 10 GB";
const description = "Tethys is a 10.24 GB coding model from Aletheore Labs. It fixes bugs and edits code with tools on one 12 GB graphics card.";

export const metadata: Metadata = {
  title,
  description,
  alternates: { canonical: "/models/tethys" },
  openGraph: { type: "website", siteName: "Aletheore", title, description, url: "/models/tethys", images: ["/labs/dawn.jpg"] },
  twitter: { card: "summary_large_image", images: ["/labs/dawn.jpg"] },
};

const [ocean, pressure, pressed] = tethys.story;
const largest = Math.max(...tethys.sizes.rows.map((r) => r.gb));

export default function TethysPage() {
  return (
    <div className="lab">
      <OceanStory>
        {[
          <div key="ocean"><h1>{ocean.title}</h1><p className="lab-sub">{ocean.body}</p></div>,
          <div key="pressure"><h2>{pressure.title}</h2><p className="lab-sub">{pressure.body}</p></div>,
          <div key="pressed"><h2>{pressed.title}</h2><p className="lab-sub">{pressed.body}</p><div className="btns"><Link className="pill lab-pill" href="#run">Run it</Link></div></div>,
        ]}
      </OceanStory>

      <section className="lab-band lab-band--sea">
        <div className="lab-in">
          <p className="lab-name" data-reveal><TethysMark />Tethys</p>
          <h2>{tethys.map.title}</h2>
          <figure className="lab-figure"><ExpertMap label={tethys.map.label} /><figcaption>{tethys.map.body}</figcaption></figure>
        </div>
      </section>

      <section className="lab-band lab-band--foam">
        <div className="lab-in">
          <h2>{tethys.facts.title}</h2>
          <dl className="lab-facts">{tethys.facts.items.map((f) => <div key={f.value}><dt>{f.value}</dt><dd>{f.body}</dd></div>)}</dl>
        </div>
      </section>

      <section className="lab-band lab-band--sea">
        <div className="lab-in lab-split">
          <div><h2>{tethys.sizes.title}</h2><p className="lab-sub">{tethys.sizes.body}</p></div>
          <div>
            <ul className="lab-sizes">
              {tethys.sizes.rows.map((r) => (
                <li key={r.name} className={r.ours ? "ours" : undefined}>
                  <h3>{r.name}</h3>
                  <i style={{ width: `${((r.gb / largest) * 100).toFixed(1)}%` }} />
                  <p><b>{r.gb.toFixed(2)} GB</b><span>{r.score}</span></p>
                </li>
              ))}
            </ul>
            <p className="lab-note">{tethys.sizes.note}</p>
          </div>
        </div>
      </section>

      <section className="lab-band lab-band--shelf" id="run">
        <div className="lab-in lab-split">
          <div><h2>{tethys.run.title}</h2><p className="lab-sub">{tethys.run.body}</p></div>
          <div>
            {TETHYS_RELEASED ? <CopyPre code={tethys.run.command} /> : null}
            <dl className="lab-spec">{tethys.run.spec.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          </div>
        </div>
      </section>
      <End />
    </div>
  );
}
