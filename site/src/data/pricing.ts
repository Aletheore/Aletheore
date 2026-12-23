/** The hosted plans are closed to new customers. This is what the site still says about them, for people who already have one. */
export type Plan = {
  id: "community" | "lite" | "flash" | "air";
  name: string;
  price: string;
  priceNote: string;
  yearlyPrice?: string;
  desc: string;
};

export const REVIEWS_END = "15 January 2027";

export const closed = {
  eyebrow: "Plans",
  title: "The hosted plans are closed to new customers.",
  intro: `We are ending pull request reviews to focus on the free, open-source CLI. Reviews on repositories that already use the GitHub App keep running until ${REVIEWS_END}, then stop.`,
  free: "The CLI, the MCP server, the local dashboard and the GitHub Action stay free and need no account.",
  existingTitle: "If you already have a plan",
  existing: "These are the plans existing customers are on. You can cancel at any time, and the refund policy still applies.",
};

export const plans: Plan[] = [
  { id: "community", name: "Community", price: "$0", priceNote: "forever", desc: "The CLI, MCP server, local dashboard and GitHub Action. Free, open source, no account." },
  { id: "lite", name: "Flash Lite", price: "$6", priceNote: "/month", desc: "Automatic PR reviews on every push, a lighter review than Flash, with $3 of AI credit a month." },
  { id: "flash", name: "Flash", price: "$15", priceNote: "/month", desc: "Automatic PR reviews on every push, with $8 of AI credit a month." },
  { id: "air", name: "AIR", price: "$40", priceNote: "/month", yearlyPrice: "$400", desc: "Everything in Flash plus managed audits, AIRview, Docs and endpoint monitoring, with up to 3 team seats and $24 of AI credit a month." },
];

export const paidPlans = plans.filter((plan) => plan.id !== "community");
