"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Menu } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { getStartedHref, moreLinks, navLinks, prefetchFor, primaryLinks } from "@/data/site-links";
import { cn } from "@/lib/utils";
import { FollowDialog } from "./follow-dialog";
import { Logo } from "./logo";

export function Header() {
  const [scrolled, setScrolled] = useState(false);
  const [followOpen, setFollowOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement>(null);
  const moreButton = useRef<HTMLButtonElement>(null);
  const lastPointer = useRef("");

  useEffect(() => {
    if (!moreOpen) return;
    const close = (e: PointerEvent) => { if (!moreRef.current?.contains(e.target as Node)) setMoreOpen(false); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [moreOpen]);

  useEffect(() => {
    const update = () => setScrolled(window.scrollY > 40);
    update();
    window.addEventListener("scroll", update, { passive: true });
    return () => window.removeEventListener("scroll", update);
  }, []);

  return (
    <header
      className={cn(
        "sticky top-0 z-40 border-b border-line bg-paper/90 backdrop-blur transition-shadow",
        scrolled && "shadow-[0_12px_34px_rgba(0,0,0,0.5)]",
      )}
    >
      <nav aria-label="Main" className="mx-auto flex max-w-[1080px] items-center justify-between px-8 py-[18px]">
        <Logo />
        <div className="hidden items-center gap-[26px] text-[13.5px] min-[900px]:flex">
          {primaryLinks.map((l) => (
            <Link key={l.href} href={l.href} prefetch={prefetchFor(l.href)} className="text-muted hover:text-ink">{l.label}</Link>
          ))}
          <div
            ref={moreRef}
            className="relative"
            onPointerEnter={(e) => { if (e.pointerType === "mouse") setMoreOpen(true); }}
            onPointerLeave={(e) => { if (e.pointerType === "mouse" && !e.currentTarget.contains(document.activeElement)) setMoreOpen(false); }}
            onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setMoreOpen(false); }}
            onKeyDown={(e) => { if (e.key === "Escape") { setMoreOpen(false); moreButton.current?.focus(); } }}
          >
            <button ref={moreButton} onPointerDown={(e) => { lastPointer.current = e.pointerType; }} onClick={() => { const mouse = lastPointer.current === "mouse"; lastPointer.current = ""; setMoreOpen(mouse ? true : (o) => !o); }} className="inline-flex items-center gap-1 text-muted hover:text-ink" aria-haspopup="true" aria-expanded={moreOpen}>
              More <ChevronDown className={cn("size-3.5 transition-transform", moreOpen && "rotate-180")} aria-hidden="true" />
            </button>
            <div className={cn("absolute right-0 top-full z-50 pt-3 transition-[opacity,visibility] duration-150", moreOpen ? "visible opacity-100" : "invisible opacity-0")}>
              <div className="flex min-w-[170px] flex-col border border-line bg-paper p-1.5 shadow-[0_12px_34px_rgba(0,0,0,0.5)]">
                {moreLinks.map((l) =>
                  l.external ? (
                    <a key={l.href} href={l.href} rel="noopener" className="px-3 py-2 text-muted hover:bg-line/40 hover:text-ink">{l.label}</a>
                  ) : (
                    <Link key={l.href} href={l.href} prefetch={prefetchFor(l.href)} onClick={() => setMoreOpen(false)} className="px-3 py-2 text-muted hover:bg-line/40 hover:text-ink">{l.label}</Link>
                  ),
                )}
                <button onClick={() => { setMoreOpen(false); setFollowOpen(true); }} aria-haspopup="dialog" className="px-3 py-2 text-left text-muted hover:bg-line/40 hover:text-ink">Follow Updates</button>
              </div>
            </div>
          </div>
          <Button asChild><a href={getStartedHref}>Get Started</a></Button>
        </div>
        <Dialog open={menuOpen} onOpenChange={setMenuOpen}>
          <DialogTrigger asChild>
            <button className="inline-flex size-10 items-center justify-center rounded-[4px] border border-line min-[900px]:hidden" aria-label="Open menu">
              <Menu className="size-5" aria-hidden="true" />
            </button>
          </DialogTrigger>
          <DialogContent side="right">
            <DialogTitle className="mb-6 font-display text-base font-bold">Menu</DialogTitle>
            <div className="flex flex-col gap-1">
              {navLinks.map((l) => (
                <a key={l.href} href={l.href} onClick={() => setMenuOpen(false)} className="rounded-[4px] px-2 py-2.5 text-[15px] hover:bg-paper">{l.label}</a>
              ))}
              <button onClick={() => { setMenuOpen(false); setFollowOpen(true); }} className="rounded-[4px] px-2 py-2.5 text-left text-[15px] hover:bg-paper">Follow Updates</button>
              <Button asChild className="mt-4"><a href={getStartedHref}>Get Started</a></Button>
            </div>
          </DialogContent>
        </Dialog>
      </nav>
      <FollowDialog open={followOpen} onOpenChange={setFollowOpen} />
    </header>
  );
}
