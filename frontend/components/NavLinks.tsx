"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/", label: "Matches", match: (p: string) => p === "/" || p.startsWith("/match") },
  { href: "/picks", label: "Picks", match: (p: string) => p.startsWith("/picks") },
  { href: "/parlays", label: "Parlays", match: (p: string) => p.startsWith("/parlays") },
  { href: "/wallet", label: "Wallet", match: (p: string) => p.startsWith("/wallet") },
  { href: "/track-record", label: "Track record", match: (p: string) => p.startsWith("/track-record") },
  { href: "/leagues", label: "Leagues", match: (p: string) => p.startsWith("/leagues") || p.startsWith("/teams") },
  { href: "/admin", label: "Status", match: (p: string) => p.startsWith("/admin") },
];

/** Top navigation with the current section highlighted. */
export function NavLinks() {
  const path = usePathname();
  return (
    <nav className="no-scrollbar ml-1 flex min-w-0 gap-1 overflow-x-auto text-[13px] sm:ml-2">
      {LINKS.map((l) => (
        <Link
          key={l.href}
          href={l.href}
          className={`shrink-0 whitespace-nowrap rounded-full px-3 py-1.5 font-semibold transition ${l.match(path) ? "bg-ink text-bg" : "text-muted hover:text-ink"}`}
        >
          {l.label}
        </Link>
      ))}
    </nav>
  );
}
