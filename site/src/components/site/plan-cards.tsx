"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { plans, type FeatureText, type Plan } from "@/data/pricing";
import { effectiveInterval, previewItems, subscribeUrl, type Interval, type TierKey } from "@/lib/pricing";

// Paddle client-side token: public by design, the same one the current site ships.
const PADDLE_TOKEN = "live_e7aef6edd9b215cd9059dab0c3d";
const PADDLE_SRC = "https://cdn.paddle.com/paddle/v2/paddle.js";

type PaddleGlobal = {
  Environment: { set: (env: string) => void };
  Initialize: (opts: { token: string }) => void;
  PricePreview: (req: { items: { priceId: string; quantity: number }[] }) => Promise<{
    data: { details: { lineItems: { formattedTotals: { total: string } }[] } };
  }>;
};

let paddleLoad: Promise<PaddleGlobal> | null = null;
function loadPaddle(): Promise<PaddleGlobal> {
  if (paddleLoad) return paddleLoad;
  paddleLoad = new Promise<PaddleGlobal>((resolve, reject) => {
    const ready = () => {
      const p = (window as unknown as { Paddle?: PaddleGlobal }).Paddle;
      if (!p) return reject(new Error("Paddle.js did not load"));
      p.Environment.set("production");
      p.Initialize({ token: PADDLE_TOKEN });
      resolve(p);
    };
    const s = document.createElement("script");
    s.src = PADDLE_SRC;
    s.async = true;
    s.onload = ready;
    s.onerror = () => reject(new Error("Paddle.js failed to load"));
    document.head.appendChild(s);
  });
  paddleLoad.catch(() => { paddleLoad = null; });
  return paddleLoad;
}

type Prices = Partial<Record<Interval, Partial<Record<TierKey, string>>>>;

function Feature({ f }: { f: FeatureText }) {
  if (typeof f === "string") return <>{f}</>;
  return (
    <>
      {f.parts.map((p, i) => (typeof p === "string" ? <span key={i}>{p}</span> : <Link key={i} href={p.href} className="fn">{p.label}</Link>))}
      {f.mark ? <sup>{f.mark}</sup> : null}
    </>
  );
}

function PlanCard({ plan, price, priceNote, interval }: { plan: Plan; price: string; priceNote: string; interval: Interval }) {
  const { cta } = plan;
  const tone = plan.flagship ? "pill--solid" : "pill--ghost";
  return (
    <article data-tier={plan.id === "community" ? undefined : plan.id} className={`card plan${plan.flagship ? " plan--flag" : ""}`} data-reveal>
      {plan.flagship ? <span className="plan__tag">Recommended</span> : null}
      <h3>{plan.name}</h3>
      <div className="price"><span key={price}>{price}</span><small>{priceNote}</small></div>
      <p style={{ marginTop: "1rem" }}>{plan.desc}</p>
      <ul className="ticks">{plan.features.map((f, i) => <li key={i}><span><Feature f={f} /></span></li>)}</ul>
      {cta.href ? (
        <a className="pill pill--ghost" href={cta.href} rel="noopener">{cta.label}</a>
      ) : (
        <a className={`pill ${tone}`} href={subscribeUrl(cta.subscribe!, effectiveInterval(cta.subscribe!, interval))} data-subscribe={cta.subscribe}>{cta.label}</a>
      )}
    </article>
  );
}

export function PlanCards() {
  const [interval, setInterval] = useState<Interval>("month");
  const [prices, setPrices] = useState<Prices>({});
  const [failed, setFailed] = useState<Interval | null>(null);

  useEffect(() => {
    // Monthly cards use the published dollar prices: Paddle's preview localizes by visitor country
    // (adds local tax, converts), which flashed odd numbers over the real ones.
    if (interval === "month") return;
    let cancelled = false;
    const items = previewItems(interval);
    (async () => {
      try {
        const paddle = await loadPaddle();
        const res = await paddle.PricePreview({ items: items.map((i) => ({ priceId: i.priceId, quantity: 1 })) });
        if (cancelled) return;
        const line = res.data.details.lineItems;
        setPrices((prev) => ({ ...prev, [interval]: Object.fromEntries(items.map((it, idx) => [it.tier, line[idx].formattedTotals.total])) }));
        setFailed(null);
      } catch {
        if (!cancelled) setFailed(interval);
      }
    })();
    return () => { cancelled = true; };
  }, [interval]);

  const shown = (plan: Plan): { price: string; note: string } => {
    if (plan.id === "community") return { price: plan.price, note: plan.priceNote };
    const eff = effectiveInterval(plan.id, interval);
    const live = eff === "year" ? prices[eff]?.[plan.id] : undefined;
    // Without a live preview, fall back to the published price for the interval.
    const price = live ?? (eff === "month" ? plan.price : plan.yearlyPrice ?? "…");
    return { price, note: eff === "month" ? "/month" : "/year" };
  };

  return (
    <>
      <div className="intervals">
        <div role="group" aria-label="Billing interval">
          {(["month", "year"] as const).map((v) => (
            <button key={v} type="button" className="chip" aria-pressed={interval === v} onClick={() => setInterval(v)}>
              {v === "month" ? "Monthly" : "Yearly · 2 months free"}
            </button>
          ))}
        </div>
        <p className="small" role="status">
          {interval === "year" && failed === "year" ? "Live yearly pricing could not be loaded right now. Published prices are shown." : interval === "year" ? "Flash Lite and Flash are monthly only." : " "}
        </p>
      </div>
      <div className="plans">
        {plans.map((p) => {
          const s = shown(p);
          return <PlanCard key={p.id} plan={p} price={s.price} priceNote={s.note} interval={interval} />;
        })}
      </div>
    </>
  );
}
