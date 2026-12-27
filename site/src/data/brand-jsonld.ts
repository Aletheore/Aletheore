import { followOptions } from "./site-links";

const url = "https://www.aletheore.com/";
const organizationId = `${url}#organization`;

/** Tells search engines the site, the GitHub organization and the social profiles are one brand. Homepage only. */
export const brandJsonLd = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Organization",
      "@id": organizationId,
      name: "Aletheore",
      alternateName: "Aletheore Labs",
      url,
      logo: `${url}icon-512.png`,
      sameAs: ["https://github.com/Aletheore", ...followOptions.map((o) => o.href)],
    },
    {
      "@type": "WebSite",
      "@id": `${url}#website`,
      name: "Aletheore",
      url,
      publisher: { "@id": organizationId },
    },
  ],
};
