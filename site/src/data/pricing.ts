import type { TierKey } from "@/lib/pricing";
import { installGitHubAppHref } from "@/data/site-links";

export type FeatureText = string | { parts: (string | { href: string; label: string })[]; mark?: "*" | "**" };

export type Plan = {
  id: "community" | TierKey;
  name: string;
  price: string;
  priceNote: string;
  /** Published yearly price, shown when Paddle's live preview is unavailable. */
  yearlyPrice?: string;
  desc: string;
  features: FeatureText[];
  flagship?: boolean;
  cta: { label: string; href?: string; subscribe?: TierKey };
};

const INSTALL = installGitHubAppHref;

export const pricingHead = {
  eyebrow: "Pricing",
  title: "Free where it can be. Paid where AI actually runs.",
  intro: "The deterministic scanner is free forever. You only pay once AI enters the picture: reviews, audits, docs.",
};

export const plans: Plan[] = [
  {
    id: "community",
    name: "Community",
    price: "$0",
    priceNote: "forever",
    desc: "Local-first. CLI, free GitHub Action, free GitHub App usage. Fully self-service.",
    features: [
      "Deterministic scan from the CLI.",
      "Targeted query and diff commands from existing evidence.",
      "Local dashboard, history, and MCP tools.",
      "GitHub Action PR comments for new secrets, vulnerabilities, and layer violations.",
      { parts: ["Free AI reviews on up to 20 pull requests a month per installation. The allowance resets monthly."], mark: "*" },
    ],
    cta: { label: "Install free", href: INSTALL },
  },
  {
    id: "lite",
    name: "Flash Lite",
    price: "$6",
    priceNote: "/month",
    desc: "Automatic PR reviews on every push, for small teams. $3 of AI credit a month, about 750 reviews.",
    features: [
      "Everything in Community.",
      {
        parts: [
          "Automatic Flash Lite reviews on every push to an open pull request, powered by $3 of AI credit each month. A lighter review than Flash that costs far less per review, so the credit goes further. It surfaces more findings with more noise: expect some that are minor or wrong. Choose Flash for fewer, cleaner findings.",
        ],
        mark: "**",
      },
      "Low-credit email alert and a per-PR review history.",
      "Monthly billing only.",
    ],
    cta: { label: "Subscribe", subscribe: "lite" },
  },
  {
    id: "flash",
    name: "Flash",
    price: "$15",
    priceNote: "/month",
    desc: "Automatic PR reviews on every push. $8 of AI credit a month, about 280 reviews.",
    flagship: true,
    features: [
      "Everything in Community.",
      {
        parts: [
          "Automatic Flash reviews on every push to an open pull request, powered by $8 of AI credit each month. Evidence-grounded. On 13 real pull requests Flash caught about 55% of human-identified bugs with about 89% of its findings judged accurate, in the same range as other leading AI reviewers (small sample, wide intervals; method and limits on the ",
          { href: "/benchmarks#pr-review-head-to-head", label: "Benchmarks page" },
          ").",
        ],
        mark: "**",
      },
      "Low-credit email alert and a per-PR review history.",
      "Monthly billing only.",
    ],
    cta: { label: "Subscribe", subscribe: "flash" },
  },
  {
    id: "air",
    name: "AIR",
    price: "$40",
    priceNote: "/month",
    yearlyPrice: "$400",
    desc: "Up to 3 team seats, $24 of AI credit a month. Everything in Flash plus the managed dashboard.",
    features: [
      { parts: ["Everything in Flash, with $24 of AI credit each month shared across PR reviews, AIRview, Docs and managed audits."], mark: "**" },
      "Managed audits and AIRview.",
      "AI-generated Docs for every public symbol: grounded in source, kept current automatically, nobody has to write one. Exportable as a single Markdown file.",
      "Slack / Teams alerts on new findings.",
      "Branch-protection Check Runs for new secrets.",
      "Endpoint health monitoring across multiple targets, with a public status API.",
      "+$6.99/mo per additional team member.",
    ],
    cta: { label: "Subscribe", subscribe: "air" },
  },
];

export const installNote = "Install it on your GitHub account or organization, then hit Subscribe above to activate Flash Lite, Flash or AIR on that installation.";

export const credit = {
  eyebrow: "What the credit actually buys",
  title: "Same $1 = 1 credit. AIR just starts with more.",
  intro: "Credit is shared across everything AI touches: reviews, audits, Docs generation. It never expires once purchased; the monthly allotment resets each cycle.",
  meters: [
    { label: "Flash Lite: $3/mo included", value: 3, display: "$3", note: "about 750 PR reviews" },
    { label: "Flash: $8/mo included", value: 8, display: "$8", note: "about 280 PR reviews" },
    { label: "AIR: $24/mo included", value: 24, display: "$24", note: "shared across reviews, AIRview, Docs and audits" },
  ],
  note: "Bars show dollars of monthly credit. Every paid plan can buy more credit any time; it never expires, and reviews pause (you get an email first) rather than overcharge you.",
};

export const footnotes = [
  {
    mark: "*",
    title: "Free AI Reviews:",
    body: "Every GitHub App installation gets free AI reviews on up to 20 pull requests a month (a new installation gets the full 20 in its first month), using the same lighter review as Flash Lite below: it surfaces more findings with more noise, so expect some that are minor or wrong. Each pull request counts once per month however many times you push to it, so pushes to a reviewed pull request are not limited by the 20; the count resets on the 1st (UTC). Free reviews share a global monthly budget and can pause for everyone if it runs out, and access may be adjusted if that changes.",
  },
  {
    mark: "**",
    title: "AI credit:",
    body: "Flash Lite includes $3, Flash includes $8 and AIR includes $24 of AI credit each month, spent as reviews and builds run, with no fixed review limit. As a guide, $3 covers about 750 PR reviews on Flash Lite (roughly 250 pull requests, each reviewed a few times as it is pushed to), and $8 covers about 280 PR reviews on Flash. On AIR the $24 is shared across PR reviews, Docs, managed audits and AIRview: as a guide it covers about 400 PR reviews (about $11 of the $24 at our measured average cost per review) with the rest left for typical use of the others, and more reviews if you use less of them, while heavy use of any one leaves less for the rest. Larger pull requests and repositories use more credit, smaller ones less. The annual AIR plan includes $20 of AI credit each month, so the 2 months free applies to the credit as well as the price. Figures are estimates from our measured average cost per review, not a guarantee.",
  },
];

export const proofChips = ["Source-grounded PR reviews", "Endpoint monitoring with file and line", "MCP tools for coding agents"];

export const enterprise = {
  eyebrow: "Enterprise",
  title: "Need something custom?",
  body: "A larger team, a custom seat or repo allotment, a procurement or security questionnaire, or billing terms the self-serve plans don't cover. Talk to us directly and we'll work out something that fits.",
  cta: { label: "Contact us", href: "mailto:support@aletheore.com?subject=Enterprise%20inquiry" },
};

export const installHref = INSTALL;
