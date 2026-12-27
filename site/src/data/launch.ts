/**
 * Hallbook launch switch. On by default since the Aletheore release that ships Hallbook (0.10.0) is out. Setting
 * NEXT_PUBLIC_HALLBOOK_LAUNCHED=0 and redeploying is the way back: the page stays reachable by its URL, noindex, but
 * leaves the nav, and the install steps say it is coming in the next release.
 *
 * The sitemap follows this flag. The llms.txt file is static; remove the /hallbook entry from it if you
 * switch it off.
 */
export const HALLBOOK_LAUNCHED = process.env.NEXT_PUBLIC_HALLBOOK_LAUNCHED !== "0";

/**
 * Council launch switch. On by default: Council has its own site (aletheorecouncil.com) and this page introduces it. Setting
 * NEXT_PUBLIC_COUNCIL_LAUNCHED=0 and redeploying is the way back: the page stays reachable by its URL, noindex, but leaves the nav
 * and the footer link.
 *
 * The sitemap follows this flag. The llms.txt file is static; remove the /council entry from it if you switch it off.
 */
export const COUNCIL_LAUNCHED = process.env.NEXT_PUBLIC_COUNCIL_LAUNCHED !== "0";

/**
 * Penteli release switch. Off until the model files are public: the Penteli page then says it is in testing, and shows no download
 * command and no links to the model's repository or Hugging Face page. Set NEXT_PUBLIC_PENTELI_RELEASED=1 and redeploy on release
 * day, after adding the LiveCodeBench score in content/labs.ts.
 */
export const PENTELI_RELEASED = process.env.NEXT_PUBLIC_PENTELI_RELEASED === "1";
