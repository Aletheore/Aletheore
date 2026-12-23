import { COUNCIL_LAUNCHED, HALLBOOK_LAUNCHED } from "./launch";

export type SiteLink = { label: string; href: string; external?: boolean };

export const internalPaths = [
  "/", "/pricing", "/developers", "/hallbook", "/council", "/benchmarks", "/dogfooding", "/status", "/changelog", "/privacy", "/terms", "/refund", "/security",
] as const;

/** Pages that exist in this app. Links to the rest are not prefetched (they would 404) until they ship. */
export const builtPaths: ReadonlySet<string> = new Set([...internalPaths]);
export const prefetchFor = (href: string): false | undefined => (builtPaths.has(href.split("#")[0]) ? undefined : false);

export const getStartedHref = "/developers#quickstart";

/** The hosted app, for people who already use it. */
export const customerSignInHref = "https://app.aletheore.com/";

export const githubActionHref = "https://github.com/marketplace/actions/aletheore";

/** Top-level bar: a few links only. Everything else sits under "More" so the header stays clean. */
export const primaryLinks: SiteLink[] = [
  { label: "Developers", href: "/developers" },
  { label: "Changelog", href: "/changelog" },
];

export const moreLinks: SiteLink[] = [
  { label: "Benchmarks", href: "/benchmarks" },
  { label: "Proof", href: "/dogfooding" },
  // Only linked once Hallbook has shipped (see data/launch.ts); the page itself stays reachable by URL, noindex.
  ...(HALLBOOK_LAUNCHED ? [{ label: "Hallbook", href: "/hallbook" }] : []),
  // Council has its own site; this page introduces it. Only linked once launched (see data/launch.ts).
  ...(COUNCIL_LAUNCHED ? [{ label: "Council", href: "/council" }] : []),
  { label: "GitHub", href: "https://github.com/Aletheore/Aletheore", external: true },
];

export const navLinks: SiteLink[] = [...primaryLinks, ...moreLinks];

export const followOptions = [
  { id: "linkedin", name: "LinkedIn", note: "Product updates and launch notes", href: "https://www.linkedin.com/company/aletheore" },
  { id: "instagram", name: "Instagram", note: "@aletheore, short demo videos", href: "https://www.instagram.com/aletheore/" },
] as const;

export const footerNote = "Evidence-grounded repository audits. Free for individuals, local-first.";

export const footerColumns: { title: string; links: SiteLink[] }[] = [
  {
    title: "Product",
    links: [
      { label: "Developers", href: "/developers" },
      { label: "Benchmarks", href: "/benchmarks" },
      // A plain followed link to Council's own site, on every page.
      ...(COUNCIL_LAUNCHED ? [{ label: "Council", href: "https://aletheorecouncil.com", external: true }] : []),
      { label: "Changelog", href: "/changelog" },
      { label: "Status", href: "/status" },
      { label: "Customer sign-in", href: customerSignInHref, external: true },
      { label: "GitHub", href: "https://github.com/Aletheore/Aletheore", external: true },
    ],
  },
  {
    title: "Community",
    links: [
      { label: "LinkedIn", href: "https://www.linkedin.com/company/aletheore", external: true },
      { label: "Sponsor", href: "https://github.com/sponsors/ArihantK15", external: true },
      { label: "Issues", href: "https://github.com/Aletheore/Aletheore/issues", external: true },
    ],
  },
  {
    title: "Legal",
    links: [
      { label: "Terms", href: "/terms" },
      { label: "Privacy", href: "/privacy" },
      { label: "Refund Policy", href: "/refund" },
      { label: "Security", href: "/security" },
    ],
  },
  { title: "Contact", links: [{ label: "support@aletheore.com", href: "mailto:support@aletheore.com", external: true }] },
];
