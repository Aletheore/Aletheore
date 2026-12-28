import type { Metadata, Viewport } from "next";
import { Geist, IBM_Plex_Mono, Instrument_Serif } from "next/font/google";
import { WebsiteCompanion } from "@/components/site/website-companion";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { Motion } from "@/components/site/motion";
import "./globals.css";
import "./redesign.css";
import "./labs.css";
import { companionEnabled } from "@/lib/companion/enabled";
import { siteMetadata } from "@/lib/site-metadata";

const plexMono = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-plex-mono", display: "swap" });
const geist = Geist({ subsets: ["latin"], variable: "--font-geist", display: "swap" });
// The one italic serif word in a headline.
const instrument = Instrument_Serif({ subsets: ["latin"], weight: "400", style: "italic", variable: "--font-instrument", display: "swap" });

export const metadata: Metadata = siteMetadata;

export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#F7F5F2", colorScheme: "light" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" data-scroll-behavior="smooth" className={`${plexMono.variable} ${geist.variable} ${instrument.variable}`}>
      <body suppressHydrationWarning>
        <Header />
        <main id="main">{children}</main>
        <Footer />
        <Motion />
        {/* Chat is off unless COMPANION_LIVE_ENABLED=1 and a provider key are set (lib/companion/enabled.ts). The
            flag is read at build time here, so changing it needs a redeploy, like every Vercel env change. */}
        <WebsiteCompanion live={companionEnabled()} />
      </body>
    </html>
  );
}
