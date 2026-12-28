import type { Metadata } from "next";
import Link from "next/link";
import { ExpertMap } from "@/components/labs/expert-map";
import { MountainScene } from "@/components/labs/mountain-scene";
import { End, Repos, Work } from "@/components/labs/sections";
import { PenteliMark } from "@/components/labs/penteli-mark";
import { SubscribedNotice } from "@/components/site/subscribed-notice";
import { labs, penteli } from "@/content/labs";
import { brandJsonLd } from "@/data/brand-jsonld";
import { getStartedHref } from "@/data/site-links";

const title = "Aletheore Labs | Small Coding Models and Open Tools for Real Code";
const description = "Aletheore Labs builds small coding models and open tools that run on the computer you own: Penteli, a 10.6 GB coding model, and the Aletheore CLI.";

export const metadata: Metadata = {
  title: { absolute: title },
  description,
  alternates: { canonical: "/" },
  openGraph: { type: "website", siteName: "Aletheore", title, description, url: "/", images: ["/labs/dawn.jpg"] },
  twitter: { card: "summary_large_image", images: ["/labs/dawn.jpg"] },
};

export default function LabsHome() {
  return (
    <div className="lab">
      <SubscribedNotice />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(brandJsonLd) }} />
      <section className="lab-paint lab-hero">
        <MountainScene view="rise" />
        <div className="lab-in">
          <h1>{labs.hero.title}</h1>
          <p className="lab-sub">{labs.hero.body}</p>
          <div className="btns">
            <Link className="pill lab-pill" href="/models/penteli">Meet Penteli</Link>
            <Link className="pill" href={getStartedHref}>Install the CLI</Link>
          </div>
        </div>
      </section>

      <section className="lab-band lab-band--sea">
        <div className="lab-in lab-intro">
          <div data-reveal>
            <p className="lab-name"><PenteliMark />Penteli</p>
            <h2>{labs.intro.title}</h2>
            <p className="lab-sub">{labs.intro.body}</p>
            <div className="btns"><Link className="pill" href="/models/penteli">See the model</Link></div>
          </div>
          <div><ExpertMap label={penteli.map.label} /></div>
        </div>
      </section>

      <section className="lab-paint lab-cli">
        <MountainScene view="route" />
        <div className="lab-in">
          <h2>{labs.cli.title}</h2>
          <p className="lab-sub">{labs.cli.body}</p>
          <div className="btns"><Link className="pill pill--solid" href="/cli">See the CLI</Link></div>
        </div>
      </section>

      <section className="lab-band">
        <div className="lab-in">
          <h2>{labs.workTitle}</h2>
          <Work />
          <div className="btns"><Link className="pill pill--ghost" href="/research">Read the research</Link></div>
        </div>
      </section>

      <Repos />
      <End />
    </div>
  );
}
