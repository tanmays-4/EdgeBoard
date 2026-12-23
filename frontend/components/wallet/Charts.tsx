/** Small dependency-free SVG charts used by the Wallet and Track Record pages. */

export function BankrollChart({ points, start }: { points: { t: string; bankroll: number; kind: string; result: string | null }[]; start: number }) {
  if (points.length < 2) return <p className="px-4 py-8 text-center text-[13px] text-muted">The chart starts once bets settle.</p>;
  const W = 640, H = 200, P = 34;
  const vals = points.map((p) => p.bankroll);
  const lo = Math.min(...vals, start) * 0.97, hi = Math.max(...vals, start) * 1.03;
  const x = (i: number) => P + (i / (points.length - 1)) * (W - P - 8);
  const y = (v: number) => H - 20 - ((v - lo) / (hi - lo || 1)) * (H - 34);
  let peak = -Infinity;
  const peaks = vals.map((v) => (peak = Math.max(peak, v)));
  const line = vals.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join("");
  const peakLine = peaks.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join("");
  // Drawdown = area between the running peak and the bankroll.
  const dd = `${peakLine}${vals.map((_, k) => { const i = vals.length - 1 - k; return `L${x(i)},${y(vals[i])}`; }).join("")}Z`;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-52 w-full" role="img" aria-label="Bankroll over time">
      {[lo, start, hi].map((v) => (
        <g key={v}>
          <line x1={P} x2={W - 8} y1={y(v)} y2={y(v)} stroke="rgb(var(--line))" strokeDasharray={v === start ? "4 4" : undefined} />
          <text x={2} y={y(v) + 3} fontSize="9" fill="rgb(var(--muted))">P{v.toFixed(0)}</text>
        </g>
      ))}
      <path d={dd} fill="rgb(255 255 255 / 0.07)" />
      <path d={peakLine} fill="none" stroke="rgb(var(--muted))" strokeWidth="1" strokeDasharray="3 3" />
      <path d={line} fill="none" stroke="rgb(var(--accent))" strokeWidth="2" />
      {points.map((p, i) =>
        p.result && p.kind !== "deposit_initial" ? (
          // Wins: filled white dots. Losses: hollow rings. Voids: small grey dots.
          <circle key={i} cx={x(i)} cy={y(p.bankroll)} r={p.result === "void" ? 2 : 3.2}
            fill={p.result.includes("won") || p.result === "partial" ? "rgb(var(--ink))" : p.result === "void" ? "rgb(var(--muted))" : "rgb(var(--bg))"}
            stroke={p.result.includes("lost") || p.result === "lost" ? "rgb(var(--ink))" : "none"} strokeWidth="1.4" />
        ) : null,
      )}
    </svg>
  );
}

export function CalibrationChart({ bins }: { bins: { predicted: number; observed: number; n: number }[] }) {
  const S = 220, P = 26;
  const c = (v: number) => P + v * (S - P - 8);
  const r = (v: number) => S - P - v * (S - P - 8);
  const maxN = Math.max(1, ...bins.map((b) => b.n));
  return (
    <svg viewBox={`0 0 ${S} ${S}`} className="mx-auto h-56 w-56" role="img" aria-label="Calibration: predicted vs observed">
      <rect x={P} y={8} width={S - P - 8} height={S - P - 8} fill="none" stroke="rgb(var(--line))" />
      <line x1={c(0)} y1={r(0)} x2={c(1)} y2={r(1)} stroke="rgb(var(--muted))" strokeDasharray="4 4" />
      {[0, 0.5, 1].map((v) => (
        <g key={v}>
          <text x={c(v) - 6} y={S - 10} fontSize="9" fill="rgb(var(--muted))">{v * 100}%</text>
          <text x={2} y={r(v) + 3} fontSize="9" fill="rgb(var(--muted))">{v * 100}%</text>
        </g>
      ))}
      {bins.map((b, i) => (
        <circle key={i} cx={c(b.predicted)} cy={r(b.observed)} r={3 + 6 * Math.sqrt(b.n / maxN)} fill="rgb(var(--ink) / 0.75)">
          <title>{`predicted ${(b.predicted * 100).toFixed(0)}%, observed ${(b.observed * 100).toFixed(0)}% (n=${b.n})`}</title>
        </circle>
      ))}
    </svg>
  );
}

/** Multi-series line chart over evenly spaced labels (weeks). null values leave gaps. */
export function TrendChart({ labels, series, fmt }: { labels: string[]; series: { name: string; values: (number | null)[]; color: string; dashed?: boolean }[]; fmt: (v: number) => string }) {
  const all = series.flatMap((s) => s.values.filter((v): v is number => v != null));
  if (labels.length < 2 || !all.length) return <p className="px-4 py-6 text-center text-[13px] text-muted">Needs at least two weeks of settled bets.</p>;
  const W = 560, H = 160, P = 40;
  const lo = Math.min(...all, 0), hi = Math.max(...all, 0) || 1;
  const x = (i: number) => P + (i / (labels.length - 1)) * (W - P - 8);
  const y = (v: number) => H - 18 - ((v - lo) / (hi - lo || 1)) * (H - 30);
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-40 w-full" role="img">
        {[lo, (lo + hi) / 2, hi].map((v) => (
          <g key={v}>
            <line x1={P} x2={W - 8} y1={y(v)} y2={y(v)} stroke="rgb(var(--line))" />
            <text x={2} y={y(v) + 3} fontSize="9" fill="rgb(var(--muted))">{fmt(v)}</text>
          </g>
        ))}
        {series.map((s) => (
          <path key={s.name} fill="none" stroke={s.color} strokeWidth="2" strokeDasharray={s.dashed ? "5 4" : undefined}
            d={s.values.map((v, i) => (v == null ? "" : `${i && s.values[i - 1] != null ? "L" : "M"}${x(i)},${y(v)}`)).join("")} />
        ))}
      </svg>
      <div className="flex flex-wrap gap-3 px-1 text-[11px] text-muted">
        {series.map((s) => (
          <span key={s.name} className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: s.color }} />{s.name}</span>
        ))}
      </div>
    </div>
  );
}
