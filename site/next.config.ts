import type { NextConfig } from "next";

const PAGES = "pricing|developers|benchmarks|dogfooding|status|changelog|privacy|terms|refund|security";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Live Hallbook search is a local-review feature: the page only fetches when HALLBOOK_API is set at build time.
  env: { NEXT_PUBLIC_HALLBOOK_LIVE: process.env.HALLBOOK_API ? "1" : "", NEXT_PUBLIC_RELEASE: process.env.VERCEL_GIT_COMMIT_SHA ?? "" },
  poweredByHeader: false,
  // A stray package-lock.json in the home directory (outside this repo) was
  // making Turbopack infer the workspace root as the home directory itself,
  // which made it try to resolve/watch the whole home folder. Pinning the
  // root here is the fix Next's own Turbopack docs recommend for a
  // misdetected root. process.cwd() is the directory `next` is run from, so
  // this is only right when it is run from site/ (the Vercel project's root
  // directory, and `npm run dev` / `npm run build` inside site/); running it
  // from the repo root would pin the wrong directory.
  turbopack: { root: process.cwd() },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "X-Frame-Options", value: "SAMEORIGIN" },
        ],
      },
    ];
  },
  // Optional, for local review: point HALLBOOK_API at `python3 scripts/hallbook-dev-api.py` to make the Hallbook page's search
  // use the real ranking. Without it the page answers from its recorded examples.
  async rewrites() {
    const api = process.env.HALLBOOK_API;
    return api ? [{ source: "/api/hallbook/:path*", destination: `${api}/api/:path*` }] : [];
  },
  async redirects() {
    return [
      // Pages of the hosted service, which has ended; the changelog says why. Temporary, so browsers and search engines do not cache it for good.
      { source: "/:page(pricing|pr-reviews|status)", destination: "/changelog", permanent: false },
      // The model's first name was public for a few hours.
      { source: "/models/tethys", destination: "/models/penteli", permanent: true },
      { source: "/index.html", destination: "/", permanent: true },
      { source: `/:slug(${PAGES}).html`, destination: "/:slug", permanent: true },
    ];
  },
};

export default nextConfig;
