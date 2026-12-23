"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/dates";
import type { MatchDetail, NewsTag } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { TeamBadge } from "../TeamBadge";
import { Card, Empty, TabSkeleton } from "./Card";

const TAG_STYLE: Record<NewsTag, string> = {
  injury: "bg-live/15 text-live",
  suspension: "bg-warn/15 text-warn",
  lineup: "bg-accent/15 text-accent",
  transfer: "bg-good/15 text-good",
  manager: "bg-ink/10 text-ink",
  other: "bg-raised text-muted",
};
const TAGS: NewsTag[] = ["injury", "suspension", "lineup", "transfer", "manager", "other"];

/** Related articles (newest first, deduplicated) with tag filters. Links open the publisher's site. */
export function NewsTab({ m }: { m: MatchDetail }) {
  const { data, loading, error } = useFetch((sig) => api.news(m.id, sig), [m.id], { refreshMs: 5 * 60_000 });
  const [filter, setFilter] = useState<NewsTag | null>(null);
  if (loading) return <TabSkeleton />;
  if (error) return <Card title="News"><Empty>Couldn’t load news ({error}).</Empty></Card>;
  if (data?.is_demo) {
    return (
      <Card title="News">
        <Empty>Demo teams are fictional, so there is no news for them. With API keys set, this tab shows articles about both teams from BBC Sport, ESPN and Google News.</Empty>
      </Card>
    );
  }
  const articles = data?.articles ?? [];
  const counts = new Map<NewsTag, number>();
  for (const a of articles) for (const t of a.tags) counts.set(t, (counts.get(t) ?? 0) + 1);
  const shown = filter ? articles.filter((a) => a.tags.includes(filter)) : articles;

  return (
    <div className="space-y-3">
      {articles.length > 0 && (
        <div className="no-scrollbar -mx-4 flex gap-1.5 overflow-x-auto px-4">
          <Chip active={!filter} onClick={() => setFilter(null)}>All {articles.length}</Chip>
          {TAGS.filter((t) => counts.get(t)).map((t) => (
            <Chip key={t} active={filter === t} onClick={() => setFilter(filter === t ? null : t)}>
              <span className="capitalize">{t}</span> {counts.get(t)}
            </Chip>
          ))}
        </div>
      )}
      {shown.length === 0 ? (
        <Card title="News"><Empty>No recent articles about these teams.</Empty></Card>
      ) : (
        <ul className="space-y-2">
          {shown.map((a) => (
            <li key={a.id}>
              <a
                href={a.url}
                target="_blank"
                rel="noopener noreferrer"
                className="block rounded-2xl border border-line bg-surface px-4 py-3 transition hover:border-accent/50"
              >
                <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                  {a.sides.map((s) => (
                    <TeamBadge key={s} name={m[s].name} logo={m[s].logo_url} size={14} />
                  ))}
                  <span className="font-semibold">{a.source}</span>
                  <span className="text-muted">· {timeAgo(a.published_at)}</span>
                  <span className="ml-auto flex gap-1">
                    {a.tags.map((t) => (
                      <span key={t} className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide ${TAG_STYLE[t]}`}>{t}</span>
                    ))}
                  </span>
                </div>
                <h4 className="text-[14px] font-bold leading-snug">{a.title}</h4>
                {a.summary && <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-muted">{a.summary}</p>}
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`shrink-0 rounded-full border px-3 py-1 text-[12px] font-semibold transition ${
        active ? "border-accent bg-accent text-accent-ink" : "border-line bg-surface text-muted hover:text-ink"
      }`}
    >
      {children}
    </button>
  );
}
