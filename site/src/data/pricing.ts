/** The hosted plans are closed to new customers and have no page. The website assistant answers questions about them from this. */
export type Plan = {
  id: "community" | "lite" | "flash" | "air";
  name: string;
  price: string;
  priceNote: string;
  yearlyPrice?: string;
  desc: string;
};

const REVIEWS_END = "15 January 2027";

export const closed = {
  title: "The hosted plans are closed to new customers.",
  intro: `We are ending pull request reviews to focus on the free, open-source CLI. Reviews on repositories that already use the GitHub App keep running until ${REVIEWS_END}, then stop.`,
  free: "The CLI, the MCP server, the local dashboard and the GitHub Action stay free and need no account.",
};

export const plans: Plan[] = [
  { id: "community", name: "Community", price: "$0", priceNote: "forever", desc: "The CLI, MCP server, local dashboard and GitHub Action. Free, open source, no account." },
  { id: "lite", name: "Flash Lite", price: "$6", priceNote: "/month", desc: "Automatic PR reviews on every push, a lighter review than Flash, with $3 of AI credit a month." },
  { id: "flash", name: "Flash", price: "$15", priceNote: "/month", desc: "Automatic PR reviews on every push, with $8 of AI credit a month." },
  { id: "air", name: "AIR", price: "$40", priceNote: "/month", yearlyPrice: "$400", desc: "Everything in Flash plus managed audits, AIRview, Docs and endpoint monitoring, with up to 3 team seats and $24 of AI credit a month." },
];
