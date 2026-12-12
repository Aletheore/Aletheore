import { Walkthrough } from "@/components/sections/walkthrough";
import { Hero } from "@/components/scenes/hero";
import { LiveGraph } from "@/components/scenes/live-graph";
import { SubscribedNotice } from "@/components/site/subscribed-notice";
import { ResolutionScene } from "@/components/scenes/resolution-scene";
import { Cta } from "@/components/sections/cta";
import { Docs } from "@/components/sections/docs";
import { Proof } from "@/components/sections/proof";
import { Surfaces } from "@/components/sections/surfaces";
import { Teams } from "@/components/sections/teams";
import { Testimonial } from "@/components/sections/testimonial";
import { Why } from "@/components/sections/why";
import { home } from "@/content/home";
import ld from "@/data/jsonld.json";

export const metadata = { alternates: { canonical: "/" } };

export default function Home() {
  return (
    <>
      <SubscribedNotice />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(ld) }} />
      <Hero />
      <div className="ticker" aria-label={`${home.evidenceStrip.label} ${home.evidenceStrip.items.join(", ")}`}>
        <div className="ticker-track" aria-hidden="true">
          {[0, 1, 2, 3].flatMap((k) => home.evidenceStrip.items.map((i) => (
            <div key={`${k}-${i}`} className="ticker-item"><span>{i}</span><i>&#9670;</i></div>
          )))}
        </div>
      </div>
      <p className="mx-auto max-w-[1080px] px-8 pt-3 text-center font-display text-[12px] text-faint">{home.evidenceStrip.label}</p>
      <Walkthrough />
      <ResolutionScene />
      <Surfaces />
      <LiveGraph />
      <Why />
      <Docs />
      <Teams />
      <Proof />
      <Testimonial />
      <Cta />
    </>
  );
}
