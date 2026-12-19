// One requestAnimationFrame loop for the whole page. Scroll-driven sections read their own progress and write styles straight onto
// their elements, so nothing goes through React state while the visitor scrolls.
export const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const range = (v: number, a: number, b: number) => clamp((v - a) / (b - a));
export const easeOutCubic = (t: number) => 1 - (1 - t) ** 3;

const subs = new Set<() => void>();
let raf = 0;
const tick = () => {
  subs.forEach((f) => f());
  raf = subs.size ? requestAnimationFrame(tick) : 0;
};
/** Run `fn` every frame until the returned stop function is called. */
export function onFrame(fn: () => void): () => void {
  subs.add(fn);
  if (!raf) raf = requestAnimationFrame(tick);
  return () => { subs.delete(fn); };
}

/** Progress (0 to 1) through a tall section whose child is position: sticky. render runs only while it is on screen and the progress moved. */
export function drive(section: HTMLElement, render: (p: number) => void): () => void {
  let last = -1;
  if (typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches) {
    // No scroll-jacking: show the finished state once.
    render(1);
    return () => {};
  }
  return onFrame(() => {
    const r = section.getBoundingClientRect();
    if (r.bottom < 0 || r.top > innerHeight) return;
    const p = clamp(-r.top / Math.max(1, r.height - innerHeight));
    if (Math.abs(p - last) < 0.00005) return;
    last = p;
    render(p);
  });
}
