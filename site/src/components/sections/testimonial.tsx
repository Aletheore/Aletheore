import { home } from "@/content/home";

export function Testimonial() {
  const t = home.testimonial;
  return (
    <section aria-labelledby="user-voice-title" className="section">
      <div className="shead" data-reveal><span id="user-voice-title" className="eyebrow">{t.eyebrow}</span></div>
      <figure className="quote" data-reveal>
        <blockquote><p>&ldquo;{t.quote}&rdquo;</p></blockquote>
        <figcaption><a href={t.href}>{t.name}</a><span>{t.meta}</span></figcaption>
      </figure>
    </section>
  );
}
