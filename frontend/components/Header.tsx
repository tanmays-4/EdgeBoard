import Link from "next/link";
import { Logo } from "./Logo";
import { NavLinks } from "./NavLinks";

/** Sticky top bar. Further sections (Picks, Parlays, Wallet, Track Record) join the nav as they ship. */
export function Header() {
  return (
    <header className="sticky top-0 z-30 border-b border-line bg-bg/70 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-5xl items-center gap-2 px-4 sm:gap-4">
        <Link href="/" aria-label="EdgeBoard home" className="shrink-0">
          <span className="sm:hidden"><Logo withWordmark={false} /></span>
          <span className="hidden sm:inline"><Logo /></span>
        </Link>
        <NavLinks />
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <span className="hidden rounded-full border border-line px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-muted xl:inline">
            Paper trading only
          </span>
        </div>
      </div>
    </header>
  );
}
