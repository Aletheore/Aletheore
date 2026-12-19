import Image from "next/image";
import Link from "next/link";
import { footerColumns, footerNote, prefetchFor } from "@/data/site-links";

export function Footer() {
  return (
    <footer className="foot">
      <div className="foot__in">
        <div>
          <Link className="brand" href="/" style={{ color: "#F7F5F2" }}><Image src="/logo-mark.png" alt="" width={26} height={26} />aletheore</Link>
          <p style={{ marginTop: "1rem", maxWidth: "22rem", fontSize: ".9rem" }}>{footerNote}</p>
          <a href="https://mcpvault.io/servers/aletheore/health?utm_source=external_badge&utm_medium=referral&utm_campaign=mcp_health_report" rel="noopener" style={{ display: "inline-block", marginTop: "1rem" }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="https://mcpvault.io/badge/aletheore.svg?theme=dark" alt="MCPVault: claimed" height={32} width={197} style={{ height: 32, width: "auto" }} />
          </a>
        </div>
        {footerColumns.map((c) => (
          <div key={c.title}>
            <h5>{c.title}</h5>
            <ul>
              {c.links.map((l) => (
                <li key={l.href}>{l.external ? <a href={l.href} rel="noopener">{l.label}</a> : <Link href={l.href} prefetch={prefetchFor(l.href)}>{l.label}</Link>}</li>
              ))}
            </ul>
          </div>
        ))}
        <div className="foot__note"><span>© Aletheore</span><span>Evidence, not summaries.</span></div>
      </div>
    </footer>
  );
}
