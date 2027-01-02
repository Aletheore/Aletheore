import type { MetadataRoute } from "next";
import { COUNCIL_LAUNCHED, HALLBOOK_LAUNCHED } from "@/data/launch";
import { internalPaths } from "@/data/site-links";
import { siteMetadata } from "@/lib/site-metadata";

const siteOrigin = siteMetadata.metadataBase!;

export default function sitemap(): MetadataRoute.Sitemap {
  return internalPaths
    .filter((path) => (path !== "/hallbook" || HALLBOOK_LAUNCHED) && (path !== "/council" || COUNCIL_LAUNCHED))
    .map((path) => ({ url: new URL(path, siteOrigin).href }));
}
