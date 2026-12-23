import type { TabId } from "@/lib/types";

const LABEL: Record<TabId, string> = {
  overview: "Overview",
  lineups: "Lineups",
  stats: "Stats",
  h2h: "Head-to-head",
  table: "Table",
  news: "News",
  prediction: "Prediction",
};

/** Sticky, horizontally scrollable tab strip under the header. */
export function TabBar({ tabs, value, onChange }: { tabs: TabId[]; value: TabId; onChange: (t: TabId) => void }) {
  return (
    <div className="sticky top-14 z-20 -mx-4 border-b border-line bg-bg/90 px-4 backdrop-blur">
      <div role="tablist" aria-label="Match sections" className="no-scrollbar flex gap-1 overflow-x-auto">
        {tabs.map((t) => {
          const active = t === value;
          return (
            <button
              key={t}
              role="tab"
              type="button"
              aria-selected={active}
              onClick={() => onChange(t)}
              className={`relative shrink-0 px-3 py-3 text-[13px] font-semibold transition ${active ? "text-ink" : "text-muted hover:text-ink"}`}
            >
              {LABEL[t]}
              {active && <span className="absolute inset-x-2 bottom-0 h-[3px] rounded-t-full bg-accent" />}
            </button>
          );
        })}
      </div>
    </div>
  );
}
