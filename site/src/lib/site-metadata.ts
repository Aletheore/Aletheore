import type { Metadata } from "next";

export const siteMetadata: Metadata = {
  metadataBase: new URL("https://www.aletheore.com"),
  title: { default: "Aletheore | Open-Source Code Intelligence for AI Agents and PR Review", template: "%s | Aletheore" },
  description:
    "Open-source code intelligence for AI agents and PR review. Map dependencies, trace change impact, and find vulnerabilities and secrets from the CLI, MCP or GitHub.",
  // Google wants a square favicon in a multiple of 48 px, crawlable, ideally also at /favicon.ico.
  icons: {
    icon: [
      { url: "/favicon.ico", sizes: "48x48" },
      { url: "/favicon-48.png", sizes: "48x48", type: "image/png" },
      { url: "/icon-192.png", sizes: "192x192", type: "image/png" },
    ],
    apple: "/apple-touch-icon.png",
  },
  openGraph: { type: "website", siteName: "Aletheore", images: ["/logo-mark.png"] },
  twitter: { card: "summary", images: ["/logo-mark.png"] },
};
