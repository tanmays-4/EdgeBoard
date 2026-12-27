"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { setAdminToken } from "@/lib/identity";
import { timeAgo } from "@/lib/dates";
import type { AdminJob, AdminProvider } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "../match/Card";

const STATUS_STYLE: Record<AdminProvider["status"], string> = {
  up: "bg-good/15 text-good",
  degraded: "bg-warn/15 text-warn",
  down: "bg-live/15 text-live",
  "not configured": "bg-raised text-muted",
  disabled: "bg-raised text-muted",
};

/** Human duration: 45s, 8m 30s, 2h 05m. */
function dur(seconds: number | null): string {
  if (seconds == null) return "–";
  if (!Number.isFinite(seconds)) return "paused";
  const s = Math.round(seconds);
  if (s < 90) return `${s}s`;
  if (s < 5400) return s % 60 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s` : `${s / 60}m`;
  const m = Math.round((s % 3600) / 60);
  return m ? `${Math.floor(s / 3600)}h ${String(m).padStart(2, "0")}m` : `${Math.floor(s / 3600)}h`;
}

function until(iso: string | null): string {
  if (!iso) return "–";
  return dur(Math.max(0, (new Date(iso).getTime() - Date.now()) / 1000));
}

/** Admin / health page: provider status, quota use, fallback chains and job runs. Refreshes every 10 s. */
export function AdminView() {
  const [tokenTick, setTokenTick] = useState(0);
  const { data, error, loading } = useFetch((sig) => api.adminStatus(sig), [tokenTick], { refreshMs: 10_000 });
  if (loading && !data) return <TabSkeleton />;
  if (error?.startsWith("401")) return <TokenPrompt onSaved={() => setTokenTick((t) => t + 1)} />;
  if (error || !data) return <Card title="System status"><Empty>Couldn’t reach the API ({error}).</Empty></Card>;
  const configured = data.providers.filter((p) => p.configured);
  const down = configured.filter((p) => p.status === "down" || p.status === "degraded");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-extrabold tracking-tight">System status</h1>
          <p className="text-[12px] text-muted">Providers, quotas, fallback order and background jobs. Updates every 10 s.</p>
        </div>
        <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
          <Pill ok={data.scheduler_running}>{data.scheduler_running ? "Scheduler running" : "Scheduler stopped"}</Pill>
          <Pill ok={down.length === 0}>{down.length === 0 ? "All configured providers up" : `${down.length} provider issue(s)`}</Pill>
          <span className="rounded-full border border-line px-2.5 py-1 text-muted">Demo mode: {data.demo_mode}</span>
          <span className="rounded-full border border-line px-2.5 py-1 text-muted">{data.websocket_clients} live socket(s)</span>
        </div>
      </div>

      <Card title="Providers">
        <div className="divide-y divide-line">
          {data.providers.map((p) => <ProviderRow key={p.provider} p={p} />)}
        </div>
      </Card>

      <Card title="Fallback order">
        <ul className="divide-y divide-line text-[13px]">
          {Object.entries(data.chains).map(([sport, c]) => (
            <li key={sport} className="grid gap-2 px-4 py-3 sm:grid-cols-[7rem_1fr]">
              <span className="font-bold capitalize">{sport}</span>
              <div className="space-y-1">
                  {c.demo && (
                    <p className="text-[12px] text-accent">Serving demo data: none of these providers has a key (or DEMO_MODE=on).</p>
                  )}
                  {(["fixtures", "live", "centre"] as const).map((role) => (
                    <div key={role} className="flex flex-wrap items-center gap-1.5">
                      <span className="w-16 text-[11px] uppercase tracking-wide text-muted">{role}</span>
                      {c[role].length === 0 ? <span className="text-[12px] text-muted">none</span> : c[role].map((name, i) => {
                        const p = data.providers.find((x) => x.provider === name);
                        return (
                          <span key={name} className="inline-flex items-center gap-1.5">
                            {i > 0 && <span className="text-muted">→</span>}
                            <span className={`rounded-md border px-2 py-0.5 text-[12px] ${p?.configured ? "border-line" : "border-dashed border-line text-muted line-through"} ${c.serving === name && role === "fixtures" ? "border-accent bg-accent/10 font-semibold" : ""}`}>
                              {name}
                            </span>
                          </span>
                        );
                      })}
                    </div>
                  ))}
              </div>
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Background jobs">
        <div className="overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead className="text-left text-[11px] text-muted">
              <tr>
                <th className="px-4 py-2 font-semibold">Job</th>
                <th className="px-2 py-2 font-semibold">Every</th>
                <th className="px-2 py-2 font-semibold">Budget</th>
                <th className="px-2 py-2 font-semibold">Last run</th>
                <th className="hidden px-2 py-2 font-semibold sm:table-cell">Result</th>
                <th className="px-4 py-2 text-right font-semibold">Runs</th>
              </tr>
            </thead>
            <tbody>
              {data.jobs.map((j) => <JobRow key={j.job} j={j} />)}
            </tbody>
          </table>
        </div>
      </Card>
      <p className="text-center text-[11px] text-muted">
        Read-only. API keys are never shown here; set them in <code className="font-mono">.env</code>. Limits and fallback order live in{" "}
        <code className="font-mono">backend/config/providers.yaml</code>.
      </p>
    </div>
  );
}

function Pill({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return <span className={`rounded-full px-2.5 py-1 ${ok ? "bg-good/15 text-good" : "bg-warn/15 text-warn"}`}>{children}</span>;
}

function ProviderRow({ p }: { p: AdminProvider }) {
  const q = p.quota;
  const usedPct = q ? Math.min(100, (q.used / q.limit) * 100) : 0;
  const reservePct = q ? (q.reserve / q.limit) * 100 : 0;
  return (
    <div className="grid gap-2 px-4 py-3 text-[13px] md:grid-cols-[11rem_1fr_15rem] md:items-center">
      <div className="flex items-center gap-2">
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide ${STATUS_STYLE[p.status]}`}>{p.status}</span>
        <span className="font-semibold">{p.provider}</span>
      </div>
      <div className="min-w-0 space-y-0.5 text-[12px] text-muted">
        {!p.configured ? (
          <span>{p.key_env ? `Set ${p.key_env} in .env to enable.` : "Disabled in providers.yaml."}</span>
        ) : (
          <>
            <div>
              Breaker <span className="font-semibold text-ink">{p.breaker.state.replace("_", "-")}</span>
              {p.breaker.state === "open" && ` · retry in ${until(p.breaker.open_until)}`}
              {" · "}errors {p.error_rate_1h == null ? "–" : `${Math.round(p.error_rate_1h * 100)}%`} of {p.attempts_1h} calls (1 h)
              {" · "}{p.rate_per_minute}/min
            </div>
            <div className="truncate">
              Last success {p.last_success_at ? timeAgo(p.last_success_at) : "never"}
              {p.last_error && p.last_error_at && (
                <span className="text-live/90" title={p.last_error}> · last error {timeAgo(p.last_error_at)}: {p.last_error}</span>
              )}
            </div>
          </>
        )}
      </div>
      <div className="text-[12px]">
        {q ? (
          <>
            <div className="mb-1 flex justify-between">
              <span className="font-semibold">{q.used} / {q.limit} <span className="font-normal text-muted">per {q.period}</span></span>
              <span className="text-muted">resets in {until(q.resets_at)}</span>
            </div>
            <div className="relative h-2 overflow-hidden rounded-full bg-raised">
              <div className={`h-full ${usedPct > 85 ? "bg-live" : usedPct > 60 ? "bg-warn" : "bg-good"}`} style={{ width: `${usedPct}%` }} />
              <div className="absolute inset-y-0 border-l border-dashed border-ink/50" style={{ left: `${100 - reservePct}%` }} title="On-demand reserve starts here" />
            </div>
          </>
        ) : (
          <span className="text-muted">No quota (rate limit only)</span>
        )}
      </div>
    </div>
  );
}

function JobRow({ j }: { j: AdminJob }) {
  const slowest = j.budget.reduce<number | null>((acc, b) => {
    const v = b.exhausted ? Infinity : b.effective_interval;
    return v == null ? acc : acc == null ? v : Math.max(acc, v);
  }, null);
  const stretched = slowest != null && slowest > j.interval_seconds * 1.05;
  return (
    <tr className="border-t border-line align-top">
      <td className="px-4 py-2.5 font-semibold">{j.job}</td>
      <td className="whitespace-nowrap px-2 py-2.5 font-mono">{dur(j.interval_seconds)}</td>
      <td className="whitespace-nowrap px-2 py-2.5 text-[12px]">
        {j.budget.length === 0 ? (
          <span className="text-muted">–</span>
        ) : stretched ? (
          <span className="text-warn" title={j.budget.map((b) => `${b.provider}: ${b.exhausted ? "budget spent" : dur(b.effective_interval)} (${b.throttled} skipped)`).join("\n")}>
            slowed to {dur(slowest)}
          </span>
        ) : (
          <span className="text-good">on schedule</span>
        )}
      </td>
      <td className="whitespace-nowrap px-2 py-2.5 text-[12px]">
        {j.last_start ? timeAgo(j.last_start) : "not yet"}
        {j.last_duration_ms != null && <span className="text-muted"> · {Math.round(j.last_duration_ms)} ms</span>}
      </td>
      <td className="hidden max-w-[240px] truncate px-2 py-2.5 text-[12px] sm:table-cell" title={j.last_error ?? j.last_result ?? ""}>
        {j.last_error ? <span className="text-live">{j.last_error}</span> : <span className="text-muted">{j.last_result ?? "–"}</span>}
      </td>
      <td className="px-4 py-2.5 text-right font-mono text-[12px]">
        {j.runs}
        {j.failures > 0 && <span className="text-live"> ({j.failures}✕)</span>}
      </td>
    </tr>
  );
}

/** Shown when the server has ADMIN_TOKEN set. The token is kept in sessionStorage for this tab only. */
function TokenPrompt({ onSaved }: { onSaved: () => void }) {
  const [value, setValue] = useState("");
  return (
    <Card title="System status">
      <form className="space-y-3 px-4 py-4" onSubmit={(e) => { e.preventDefault(); setAdminToken(value.trim() || null); onSaved(); }}>
        <p className="text-[13px] text-muted">This server needs an admin token (ADMIN_TOKEN in the backend .env). It is kept only for this tab.</p>
        <div className="flex gap-2">
          <input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Admin token"
            className="min-w-0 flex-1 rounded-full border border-line bg-surface px-3 py-1.5 text-[13px]" placeholder="Admin token" />
          <button type="submit" className="rounded-full bg-accent px-4 py-1.5 text-[13px] font-semibold text-accent-ink">Unlock</button>
        </div>
      </form>
    </Card>
  );
}
