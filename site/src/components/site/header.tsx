"use client";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { getStartedHref, moreLinks, prefetchFor, primaryLinks, seaPaths, type SiteLink } from "@/data/site-links";
import { FollowDialog } from "./follow-dialog";

const here = (path: string, href: string) => (href === "/" ? path === "/" : path === href || path.startsWith(href + "/"));

function NavLink({ l, path, onClick }: { l: SiteLink; path: string; onClick?: () => void }) {
  return l.external ? (
    <a href={l.href} rel="noopener">{l.label}</a>
  ) : (
    <Link href={l.href} prefetch={prefetchFor(l.href)} onClick={onClick} aria-current={here(path, l.href) ? "page" : undefined}>{l.label}</Link>
  );
}

export function Header() {
  const path = usePathname();
  // Menus are tied to the page they were opened on, so navigating closes them without an effect.
  const [openAt, setOpenAt] = useState<string | null>(null);
  const [moreAt, setMoreAt] = useState<string | null>(null);
  const open = openAt === path;
  const more = moreAt === path;
  const setOpen = (v: boolean | ((x: boolean) => boolean)) => setOpenAt((cur) => ((typeof v === "function" ? v(cur === path) : v) ? path : null));
  const setMore = (v: boolean | ((x: boolean) => boolean)) => setMoreAt((cur) => ((typeof v === "function" ? v(cur === path) : v) ? path : null));
  const [follow, setFollow] = useState(false);
  const sea = seaPaths.has(path);
  const bar = useRef<HTMLElement>(null);
  const moreRef = useRef<HTMLLIElement>(null);

  useEffect(() => {
    if (!sea) return;
    const mark = () => { if (bar.current) bar.current.dataset.scrolled = String(scrollY > 40); };
    mark();
    addEventListener("scroll", mark, { passive: true });
    return () => removeEventListener("scroll", mark);
  }, [sea, path]);
  useEffect(() => { document.body.classList.toggle("menu", open); }, [open]);
  useEffect(() => {
    if (!more) return;
    const close = (e: PointerEvent) => { if (!moreRef.current?.contains(e.target as Node)) setMore(false); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [more]);

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header ref={bar} className={`nav${sea ? " nav--sea" : ""}${open ? " open" : ""}`}>
        <div className="nav__in">
          <Link className="brand" href="/" aria-label="Aletheore Labs home">
            <Image src="/logo-mark.png" alt="" width={26} height={26} priority />aletheore labs
          </Link>
          <nav aria-label="Main">
            <ul>
              {primaryLinks.map((l) => <li key={l.href}><NavLink l={l} path={path} /></li>)}
              <li ref={moreRef} className="more" onKeyDown={(e) => { if (e.key === "Escape") setMore(false); }}>
                <button type="button" aria-expanded={more} aria-haspopup="menu" onClick={() => setMore((v) => !v)}>More <span aria-hidden="true">▾</span></button>
                {more ? (
                  <div className="more__menu" role="menu">
                    {moreLinks.map((l) => <NavLink key={l.href} l={l} path={path} onClick={() => setMore(false)} />)}
                    <button type="button" onClick={() => { setMore(false); setFollow(true); }} aria-haspopup="dialog">Follow Updates</button>
                  </div>
                ) : null}
              </li>
            </ul>
          </nav>
          <div className="nav__cta">
            <Link className="pill pill--solid pill--sm" href={getStartedHref}>Install the CLI</Link>
            <button type="button" className="burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}><i /></button>
          </div>
        </div>
        <div className="progress" aria-hidden="true" />
      </header>
      <div className="drawer">
        {[...primaryLinks, ...moreLinks].map((l) => <NavLink key={l.href} l={l} path={path} onClick={() => setOpen(false)} />)}
        <a href="#" onClick={(e) => { e.preventDefault(); setOpen(false); setFollow(true); }}>Follow Updates</a>
        <Link className="pill pill--solid" href={getStartedHref} onClick={() => setOpen(false)}>Install the CLI</Link>
      </div>
      <FollowDialog open={follow} onOpenChange={setFollow} />
    </>
  );
}
