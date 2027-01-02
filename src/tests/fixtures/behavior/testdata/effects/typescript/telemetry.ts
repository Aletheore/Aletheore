import { Counter } from "prom-client";
const paid = new Counter({ name: "paid_total", help: "x" });
export function f(visits: Visits) {
  paid.inc();  // effect: metric paid_total
  console.warn("x");  // effect: log warn
  visits.inc();  // not an effect
}
