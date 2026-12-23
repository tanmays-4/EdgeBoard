/* eslint-disable @next/next/no-img-element */

/** Team crest from the provider, or a coloured monogram when there is none (demo teams). */
export function TeamBadge({ name, logo, size = 20 }: { name: string; logo: string | null; size?: number }) {
  if (logo) {
    return <img src={logo} alt="" width={size} height={size} loading="lazy" className="shrink-0 object-contain" style={{ width: size, height: size }} />;
  }
  // Stable hue from the name (djb2 hash) so each team keeps its colour.
  let h = 5381;
  for (const c of name) h = ((h << 5) + h + c.charCodeAt(0)) | 0;
  // Monochrome monogram: a stable grey (18-40% lightness) per team.
  const light = 18 + (Math.abs(h) % 23);
  const initials = name
    .split(/\s+/)
    .filter((w) => /^[A-Za-z]/.test(w))
    .slice(0, 2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
  return (
    <span
      aria-hidden="true"
      className="grid shrink-0 place-items-center rounded-full border border-white/15 text-[9px] font-bold text-white"
      style={{ width: size, height: size, background: `hsl(0 0% ${light}%)` }}
    >
      {initials}
    </span>
  );
}
