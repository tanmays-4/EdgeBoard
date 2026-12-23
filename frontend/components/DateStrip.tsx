"use client";

import { useEffect, useRef } from "react";
import { dateStrip } from "@/lib/dates";

/** Horizontally scrolling day picker: Yesterday, Today, then the next 7 days. */
export function DateStrip({ today, value, onChange }: { today: string; value: string; onChange: (d: string) => void }) {
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => activeRef.current?.scrollIntoView({ inline: "center", block: "nearest" }), [value]);
  return (
    <div className="no-scrollbar -mx-4 flex gap-1.5 overflow-x-auto px-4 py-1" role="tablist" aria-label="Date">
      {dateStrip(today).map(({ day, label, sub }) => {
        const active = day === value;
        return (
          <button
            key={day}
            ref={active ? activeRef : undefined}
            role="tab"
            aria-selected={active}
            type="button"
            onClick={() => onChange(day)}
            className={`flex min-w-[68px] shrink-0 flex-col items-center rounded-xl border px-2.5 py-1.5 transition ${
              active ? "border-accent bg-accent/10 text-ink" : "border-line bg-surface text-muted hover:text-ink"
            }`}
          >
            <span className={`text-[12px] ${active ? "font-bold" : "font-semibold"}`}>{label}</span>
            <span className="text-[11px]">{sub}</span>
          </button>
        );
      })}
    </div>
  );
}
