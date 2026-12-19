"use client";
import { useEffect, useState } from "react";
import {
  bannerFor, bannerForHttp, formatLatency, formatUptime, latestCheck, REFRESH_INTERVAL_MS, sortEndpoints, STATUS_API, statusLabel,
  unreachableBanner, type Banner, type Endpoint,
} from "@/lib/status";

const LOADING: Banner = { state: "loading", title: "Checking status…", subtitle: "Loading the latest results from the public status API." };

export function StatusBoard() {
  const [banner, setBanner] = useState<Banner>(LOADING);
  const [endpoints, setEndpoints] = useState<Endpoint[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function refresh() {
      let res: Response;
      try { res = await fetch(STATUS_API); } catch { if (!cancelled) setBanner(unreachableBanner); return; }
      const http = bannerForHttp(res.status);
      if (http) { if (!cancelled) setBanner(http); return; }
      const body = (await res.json().catch(() => null)) as { endpoints?: Endpoint[] } | null;
      const list = body && Array.isArray(body.endpoints) ? body.endpoints : [];
      if (cancelled) return;
      setBanner(bannerFor(list));
      setEndpoints(list);
    }
    void refresh();
    const id = setInterval(refresh, REFRESH_INTERVAL_MS);
    return () => { cancelled = true; clearInterval(id); };
  }, []);

  const checked = endpoints ? latestCheck(endpoints) : 0;
  return (
    <div>
      <div className="sbanner" data-state={banner.state} role="status" aria-live="polite">
        <div><h2>{banner.title}</h2><p>{banner.subtitle}</p></div>
      </div>
      <p className="small" style={{ display: "flex", justifyContent: "space-between", gap: "1rem", flexWrap: "wrap" }}>
        <span>{checked ? `Last checked ${new Date(checked).toLocaleString()}` : " "}</span>
        <span>{endpoints ? `${endpoints.length} endpoints monitored` : " "}</span>
      </p>
      <div className="tbl" role="region" aria-label="Endpoint status" tabIndex={0}>
        <table>
          <thead><tr><th scope="col">Endpoint</th><th scope="col">Status</th><th scope="col" className="num">Latency</th><th scope="col" className="num">7-day uptime</th></tr></thead>
          <tbody>
            {endpoints === null ? (
              <tr><td colSpan={4}>Loading…</td></tr>
            ) : endpoints.length === 0 ? (
              <tr><td colSpan={4}>No endpoints reported.</td></tr>
            ) : sortEndpoints(endpoints).map((e) => (
              <tr key={`${e.method} ${e.path}`}>
                <td><span className="mono m">{e.method}</span> <code>{e.path}</code></td>
                <td><span className={`chip ${e.reachable ? "chip--ok" : "chip--stamp"}`}><i className="d" />{statusLabel(e)}</span></td>
                <td className="num">{formatLatency(e)}</td>
                <td className="num">{formatUptime(e)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
